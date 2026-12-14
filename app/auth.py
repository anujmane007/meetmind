import asyncio
import uuid
from datetime import timedelta
from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.errors import ApiError
from app.models import User, utcnow

ALGORITHM = "HS256"
_passwords = CryptContext(schemes=["bcrypt"])
_bearer = HTTPBearer(auto_error=False)


async def register_user(session: AsyncSession, email: str, password: str) -> User:
    # bcrypt is deliberately slow, so keep it off the event loop.
    hashed = await asyncio.to_thread(_passwords.hash, password)
    user = User(email=email, hashed_password=hashed)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        raise ApiError(409, "email_taken", "This email is already registered") from None
    return user


async def authenticate(session: AsyncSession, email: str, password: str) -> User:
    user = await session.scalar(select(User).where(User.email == email))
    if user is None:
        # Spend the same time as a real check so emails can't be enumerated.
        await asyncio.to_thread(_passwords.dummy_verify)
        valid = False
    elif len(password.encode()) > 72:
        valid = False
    else:
        valid = await asyncio.to_thread(_passwords.verify, password, user.hashed_password)
    if user is None or not valid:
        raise ApiError(401, "invalid_credentials", "Incorrect email or password")
    return user


def create_access_token(user_id: uuid.UUID) -> str:
    settings = get_settings()
    now = utcnow()
    claims = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=ALGORITHM)


def verify_token(token: str) -> uuid.UUID:
    try:
        claims = jwt.decode(
            token,
            get_settings().jwt_secret,
            algorithms=[ALGORITHM],
            options={"require": ["sub", "exp"]},
        )
        return uuid.UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError):
        raise _unauthorized("Invalid or expired token") from None


def _unauthorized(message: str) -> ApiError:
    return ApiError(401, "unauthorized", message, {"WWW-Authenticate": "Bearer"})


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    if credentials is None:
        raise _unauthorized("Missing bearer token")
    user = await session.get(User, verify_token(credentials.credentials))
    if user is None:
        raise _unauthorized("Invalid or expired token")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]
