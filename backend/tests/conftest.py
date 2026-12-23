"""Shared fixtures. Tests never touch a database whose name does not end in `_test`."""

import asyncio
import os
import re
import secrets
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from krikbuzz.config import Settings

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
DEFAULT_TEST_DATABASE_URL = (
    "postgresql+asyncpg://krikbuzz@127.0.0.1:5433/krikbuzz_test"  # password supplied via env
)
TEST_JWT_SECRET = secrets.token_urlsafe(48)
_SAFE_TEST_DB = re.compile(r"^[a-z0-9_]+_test$")
_ALLOWED_LOCAL_ENV_KEYS = frozenset({"TEST_DATABASE_URL", "DATABASE_URL"})


def _load_local_env() -> None:
    """Populate unset test database vars from a local `.env` outside CI.

    Explicit environment variables always take precedence, and CI never reads local `.env` files.
    """
    if os.environ.get("CI"):
        return
    for env_path in (BACKEND_DIR / ".env", REPO_ROOT / ".env"):
        if not env_path.is_file():
            continue
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key not in _ALLOWED_LOCAL_ENV_KEYS or key in os.environ:
                continue
            value = value.strip().strip('"').strip("'")
            if value:
                os.environ[key] = value


_load_local_env()


def make_settings(**overrides: object) -> Settings:
    """Settings that ignore any local .env file and need no real services."""
    values: dict[str, object] = {
        "app_env": "test",
        "log_level": "WARNING",
        "log_format": "text",
        "database_url": DEFAULT_TEST_DATABASE_URL,
        "ready_cache_s": 0,
        "live_enabled": False,
        **overrides,
    }
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


async def run_alembic(fn: object, url: str, revision: str) -> None:
    # Alembic's async env starts its own event loop, so it must run off this loop's thread.
    await asyncio.to_thread(fn, alembic_config(url), revision)  # type: ignore[operator]


def database_name(url: str) -> str:
    return make_url(url).database or ""


def assert_test_database(url: str) -> None:
    name = database_name(url)
    if not _SAFE_TEST_DB.match(name):
        pytest.fail(f"refusing to use database {name!r}: test database names must end in _test")


async def ensure_database(url: str) -> None:
    """Create the isolated test database if needed. Skip locally when PostgreSQL is
    unreachable; fail instead when REQUIRE_DB=1 (CI)."""
    assert_test_database(url)
    name = database_name(url)
    admin = create_async_engine(
        make_url(url).set(database="postgres"),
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


def sibling_database_url(url: str, suffix: str) -> str:
    """`.../krikbuzz_test` -> `.../krikbuzz_<suffix>_test`, so suites cannot disturb each other."""
    name = database_name(url)
    return (
        make_url(url)
        .set(database=f"{name.removesuffix('_test')}_{suffix}_test")
        .render_as_string(hide_password=False)
    )


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def database(test_database_url: str) -> str:
    """An empty-or-whatever isolated database for connectivity tests."""
    await ensure_database(test_database_url)
    return test_database_url


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def migrations_database(test_database_url: str) -> str:
    """A separate database for tests that upgrade and downgrade the schema."""
    url = sibling_database_url(test_database_url, "migrations")
    await ensure_database(url)
    return url


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def schema_database(test_database_url: str) -> str:
    """The test database with every migration applied (used by the authentication tests)."""
    url = sibling_database_url(test_database_url, "schema")
    await ensure_database(url)
    await run_alembic(command.upgrade, url, "head")
    return url


@pytest_asyncio.fixture
async def db_engine(database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def schema_engine(schema_database: str) -> AsyncIterator[AsyncEngine]:
    """Engine on the migrated database, with the tables emptied before each test."""
    assert_test_database(schema_database)
    engine = create_async_engine(schema_database, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE TABLE users, rate_counters CASCADE"))
    yield engine
    await engine.dispose()
