"""Async engine and session helpers.

Transaction convention: a session never commits implicitly. Code that writes opens a transaction
with `session_scope()` (commit on success, rollback on any exception) or `async with
session.begin()` when it already holds a session. Read-only code may use a bare session.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from krikbuzz.config import Settings
from krikbuzz.infra.db.connect import prepare_asyncpg_connection


def create_engine(settings: Settings) -> AsyncEngine:
    """Create the engine. No connection is opened until first use."""
    spec = prepare_asyncpg_connection(
        settings.database_url,
        ssl_mode=settings.db_ssl_mode,
        ssl_ca_file=settings.db_ssl_ca_file,
        connect_timeout_s=settings.db_connect_timeout_s,
        statement_timeout_ms=settings.db_statement_timeout_ms,
        is_production=settings.is_production,
    )
    return create_async_engine(
        spec.url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_s,
        pool_recycle=settings.db_pool_recycle_s,
        pool_pre_ping=True,
        connect_args=spec.connect_args,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def session_scope(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Yield a session inside one transaction: commit on success, roll back on error."""
    async with factory() as session, session.begin():
        yield session
