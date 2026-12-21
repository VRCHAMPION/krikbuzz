"""Shared fixtures. Tests never touch a database whose name does not end in `_test`."""

import os
import re
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from krikbuzz.config import Settings

DEFAULT_TEST_DATABASE_URL = (
    "postgresql+asyncpg://krikbuzz:krikbuzz_dev@127.0.0.1:5433/krikbuzz_test"  # local dev default
)
_SAFE_TEST_DB = re.compile(r"^[a-z0-9_]+_test$")


def make_settings(**overrides: object) -> Settings:
    """Settings that ignore any local .env file and need no real services."""
    values: dict[str, object] = {
        "app_env": "test",
        "log_level": "WARNING",
        "log_format": "text",
        "database_url": DEFAULT_TEST_DATABASE_URL,
        "ready_cache_s": 0,
        **overrides,
    }
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def database(test_database_url: str) -> str:
    """Ensure the isolated test database exists and return its URL.

    Skips locally when PostgreSQL is unreachable; fails instead when REQUIRE_DB=1 (CI).
    """
    url = make_url(test_database_url)
    name = url.database or ""
    if not _SAFE_TEST_DB.match(name):
        pytest.fail(f"refusing to use database {name!r}: test database names must end in _test")
    admin = create_async_engine(
        url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
        connect_args={"timeout": 3},
    )
    try:
        async with admin.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{name}"'))  # name validated above
    except Exception as exc:
        message = f"PostgreSQL not reachable for tests ({type(exc).__name__})"
        if os.environ.get("REQUIRE_DB") == "1":
            pytest.fail(message)
        pytest.skip(message)
    finally:
        await admin.dispose()
    return test_database_url


@pytest_asyncio.fixture
async def db_engine(database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database, poolclass=NullPool)
    yield engine
    await engine.dispose()
