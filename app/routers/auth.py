from fastapi import APIRouter

from app.auth import SessionDep, authenticate, create_access_token, register_user
from app.config import get_settings
from app.schemas import LoginRequest, RegisterRequest, TokenOut, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=201)
async def register(body: RegisterRequest, session: SessionDep):
    return await register_user(session, body.email, body.password)


@router.post("/login", response_model=TokenOut)
async def login(body: LoginRequest, session: SessionDep):
    user = await authenticate(session, body.email, body.password)
    return TokenOut(
        access_token=create_access_token(user.id),
        expires_in=get_settings().jwt_expire_minutes * 60,
    )
