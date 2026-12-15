"""Async SQLAlchemy engine and session factory management."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from aegisgate.config import get_settings
from aegisgate.db.base import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_engine_and_sessionmaker(
    database_url: str,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Build an async engine and expire_on_commit=False sessionmaker."""
    connect_args: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    engine = create_async_engine(
        database_url,
        echo=False,
        future=True,
        connect_args=connect_args,
    )
    factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    return engine, factory


def get_engine(database_url: str | None = None) -> AsyncEngine:
    """Return or initialize the process-wide async engine."""
    global _engine, _session_factory
    if _engine is None:
        url = database_url or get_settings().database_url
        _engine, _session_factory = create_engine_and_sessionmaker(url)
    return _engine


def get_session_factory(database_url: str | None = None) -> async_sessionmaker[AsyncSession]:
    """Return or initialize the process-wide async sessionmaker."""
    global _engine, _session_factory
    if _session_factory is None:
        url = database_url or get_settings().database_url
        _engine, _session_factory = create_engine_and_sessionmaker(url)
    return _session_factory


async def init_db(engine: AsyncEngine | None = None) -> None:
    """Import all ORM models and create missing database tables."""
    import aegisgate.db.models  # noqa: F401

    target_engine = engine or get_engine()
    async with target_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def dispose_engine() -> None:
    """Dispose the global async engine cleanly."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
