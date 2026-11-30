import ssl
from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings

BACKEND_DIR = Path(__file__).resolve().parents[2]


def db_connect_args() -> dict[str, Any]:
    """TLS with certificate verification for managed PostgreSQL when a CA file is configured."""
    settings = get_settings()
    if not settings.database_url.startswith("postgresql") or not settings.database_ca_file:
        return {}
    ca = Path(settings.database_ca_file)
    if not ca.is_absolute():
        ca = BACKEND_DIR / ca
    if not ca.is_file():
        raise RuntimeError(f"BAC_DATABASE_CA_FILE not found: {ca}")
    return {"ssl": ssl.create_default_context(cafile=str(ca))}  # verifies the chain and the host name


@lru_cache
def get_engine() -> AsyncEngine:
    settings = get_settings()
    kwargs: dict = {"pool_pre_ping": True, "connect_args": db_connect_args()}
    if settings.database_url.startswith("postgresql"):
        kwargs.update(pool_size=settings.db_pool_size, max_overflow=settings.db_pool_size)
    return create_async_engine(settings.database_url, **kwargs)


@lru_cache
def _default_factory() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency; background jobs open their own sessions from this factory."""
    return _default_factory()


async def get_db() -> AsyncIterator[AsyncSession]:
    async with _default_factory()() as session:
        yield session
