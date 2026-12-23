"""Fixtures for the live-match tests: a migrated PostgreSQL database of their own."""

from collections.abc import AsyncIterator

import pytest_asyncio
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from krikbuzz.app.live.service import LiveService
from krikbuzz.infra.db.engine import create_session_factory
from tests.conftest import assert_test_database, ensure_database, make_settings, run_alembic
from tests.conftest import sibling_database_url as _sibling

LIVE_TABLES = (
    "predictions, leaderboard_totals, ops_events, outbox_events, ball_commentary, balls, "
    "simulator_leases, match_cycles, match_streams"
)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def live_database(test_database_url: str) -> str:
    url = _sibling(test_database_url, "live")
    await ensure_database(url)
    await run_alembic(command.upgrade, url, "head")
    return url


@pytest_asyncio.fixture
async def live_engine(live_database: str) -> AsyncIterator[AsyncEngine]:
    assert_test_database(live_database)
    engine = create_async_engine(live_database, pool_size=10, max_overflow=20)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE TABLE {LIVE_TABLES} RESTART IDENTITY CASCADE"))
        await conn.execute(text("TRUNCATE TABLE users, rate_counters CASCADE"))
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def sessions(live_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(live_engine)


def make_service(
    sessions: async_sessionmaker[AsyncSession], instance: str = "test:1:a", **overrides: object
) -> LiveService:
    settings = make_settings(database_url="postgresql+asyncpg://unused/unused_test", **overrides)
    return LiveService(sessions, settings, instance)


@pytest_asyncio.fixture
async def service(sessions: async_sessionmaker[AsyncSession]) -> LiveService:
    svc = make_service(sessions)
    await svc.initialize()
    return svc
