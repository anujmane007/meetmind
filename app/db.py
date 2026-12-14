from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.config import get_settings

SessionFactory = async_sessionmaker[AsyncSession]


def make_session_factory(engine: AsyncEngine) -> SessionFactory:
    return async_sessionmaker(engine, expire_on_commit=False)


def make_worker_engine() -> AsyncEngine:
    """Engine for one Celery task.

    Every task runs in its own event loop and asyncpg connections cannot move
    between loops, so nothing may be pooled.
    """
    return create_async_engine(get_settings().database_url, poolclass=NullPool)


# Connects lazily, so importing this module needs no running database.
engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
_api_sessions = make_session_factory(engine)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with _api_sessions() as session:
        yield session
