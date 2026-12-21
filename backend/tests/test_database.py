"""Tests that need a real PostgreSQL server (an isolated `*_test` database)."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from krikbuzz.api.deps import get_session
from krikbuzz.infra.db.engine import create_engine, create_session_factory, session_scope
from krikbuzz.infra.db.health import check_database
from krikbuzz.main import create_app
from tests.conftest import make_settings

pytestmark = pytest.mark.db

BACKEND_DIR = Path(__file__).resolve().parents[1]


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


async def test_database_connectivity(db_engine: AsyncEngine) -> None:
    async with db_engine.connect() as conn:
        assert await conn.scalar(text("SELECT 1")) == 1
    assert await check_database(db_engine, timeout_s=3) is True


async def test_session_scope_commits_on_success_and_rolls_back_on_error(database: str) -> None:
    engine = create_engine(make_settings(database_url=database))
    factory = create_session_factory(engine)
    try:
        async with session_scope(factory) as session:
            await session.execute(text("CREATE TEMP TABLE scratch (n int)"))
        # A failing block must not leave its work behind.
        with pytest.raises(RuntimeError):
            async with session_scope(factory) as session:
                await session.execute(text("SELECT 1"))
                raise RuntimeError("boom")
        async with factory() as session:
            assert await session.scalar(text("SELECT 1")) == 1
    finally:
        await engine.dispose()


async def test_rollback_discards_writes(db_engine: AsyncEngine) -> None:
    """Uses a real table created and dropped inside one connection, never shared state."""
    async with db_engine.connect() as conn:
        await conn.execute(text("CREATE TABLE _tx_probe (n int)"))
        await conn.commit()
        try:
            with pytest.raises(RuntimeError):
                async with conn.begin():
                    await conn.execute(text("INSERT INTO _tx_probe VALUES (1)"))
                    raise RuntimeError("abort")
            assert await conn.scalar(text("SELECT count(*) FROM _tx_probe")) == 0
        finally:
            await conn.rollback()
            await conn.execute(text("DROP TABLE _tx_probe"))
            await conn.commit()


async def test_readiness_succeeds_against_real_database(database: str) -> None:
    app = create_app(make_settings(database_url=database))
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.get("/api/ready")
    assert response.status_code == 200
    assert response.json() == {"ready": True}


async def test_get_session_dependency_serves_requests(database: str) -> None:
    app: FastAPI = create_app(make_settings(database_url=database))

    @app.get("/db-probe")
    async def db_probe(session: Annotated[AsyncSession, Depends(get_session)]) -> dict[str, int]:
        return {"value": int(await session.scalar(text("SELECT 41 + 1")) or 0)}

    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.get("/db-probe")
    assert response.json() == {"value": 42}


async def test_migrations_apply_and_revert(database: str, db_engine: AsyncEngine) -> None:
    """Runs the real Alembic environment against the isolated test database."""
    config = alembic_config(database)
    await _run_alembic(command.upgrade, config, "head")
    async with db_engine.connect() as conn:
        version = await conn.scalar(text("SELECT version_num FROM alembic_version"))
    assert version == "0001_baseline"
    await _run_alembic(command.downgrade, config, "base")
    async with db_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM alembic_version")) == 0


async def _run_alembic(fn: object, config: Config, revision: str) -> None:
    import asyncio

    # Alembic's async env starts its own event loop, so it must run off this loop's thread.
    await asyncio.to_thread(fn, config, revision)  # type: ignore[operator]


@pytest.fixture(autouse=True)
async def _ensure_no_leftover_probe(db_engine: AsyncEngine) -> AsyncIterator[None]:
    yield
    async with db_engine.connect() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS _tx_probe"))
        await conn.commit()
