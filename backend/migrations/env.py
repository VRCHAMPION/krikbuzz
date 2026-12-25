"""Alembic environment (async). The URL is taken from `sqlalchemy.url` if set programmatically
(tests do this), otherwise from `MIGRATION_DATABASE_URL` or `DATABASE_URL` in the environment.

Reading database settings directly from `os.environ` keeps the migration container least-privilege
(it does not need `JWT_SECRET` or AI credentials) while enforcing identical production TLS checks.
"""

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from krikbuzz.infra.db import models  # noqa: F401  (registers tables on Base.metadata)
from krikbuzz.infra.db.base import Base
from krikbuzz.infra.db.connect import prepare_asyncpg_connection

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    override = config.get_main_option("sqlalchemy.url")
    if override:
        return override
    url = (
        os.environ.get("MIGRATION_DATABASE_URL", "").strip()
        or os.environ.get("DATABASE_URL", "").strip()
    )
    if not url:
        raise RuntimeError("DATABASE_URL (or MIGRATION_DATABASE_URL) is required for migrations")
    return url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    override = config.get_main_option("sqlalchemy.url")
    if override:
        spec = prepare_asyncpg_connection(override, for_migrations=True)
    else:
        url = _database_url()
        ssl_mode = os.environ.get("DB_SSL_MODE", "")
        ssl_ca_file = os.environ.get("DB_SSL_CA_FILE", "") or None
        timeout_raw = os.environ.get("DB_CONNECT_TIMEOUT_S", "5.0")
        is_prod = os.environ.get("APP_ENV", "").strip().lower() == "production"
        spec = prepare_asyncpg_connection(
            url,
            ssl_mode=ssl_mode,
            ssl_ca_file=ssl_ca_file,
            connect_timeout_s=float(timeout_raw),
            is_production=is_prod,
            for_migrations=True,
        )
    engine = create_async_engine(spec.url, poolclass=pool.NullPool, connect_args=spec.connect_args)
    async with engine.connect() as connection:
        await connection.run_sync(_run_sync)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
