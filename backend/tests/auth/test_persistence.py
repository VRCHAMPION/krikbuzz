"""Migration, constraint and restart behaviour of the user tables (isolated *_test databases)."""

import asyncio
import uuid

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from tests.auth.helpers import bearer, login, running_app, signup
from tests.conftest import assert_test_database, run_alembic

pytestmark = pytest.mark.db

HEAD = "0004_predictions_and_leaderboard"


async def tables_and_version(url: str) -> tuple[set[str], str | None]:
    assert_test_database(url)
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            names = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
            version = (
                await conn.scalar(text("SELECT version_num FROM alembic_version"))
                if "alembic_version" in names
                else None
            )
        return names, version
    finally:
        await engine.dispose()


async def reset(url: str) -> None:
    """Empty the isolated migrations database (never any other)."""
    assert_test_database(url)
    engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
    finally:
        await engine.dispose()


async def test_clean_upgrade_downgrade_and_reupgrade(migrations_database: str) -> None:
    url = migrations_database
    await reset(url)

    await run_alembic(command.upgrade, url, "head")
    names, version = await tables_and_version(url)
    assert version == HEAD
    assert {"users", "rate_counters"} <= names

    await run_alembic(command.downgrade, url, "0001_baseline")
    names, version = await tables_and_version(url)
    assert version == "0001_baseline"
    assert not {"users", "rate_counters"} & names

    await run_alembic(command.upgrade, url, "head")
    names, version = await tables_and_version(url)
    assert version == HEAD
    assert {"users", "rate_counters"} <= names


async def test_upgrade_from_an_existing_baseline_database(migrations_database: str) -> None:
    url = migrations_database
    await reset(url)
    await run_alembic(command.upgrade, url, "0001_baseline")
    assert (await tables_and_version(url))[1] == "0001_baseline"
    await run_alembic(command.upgrade, url, "head")
    assert (await tables_and_version(url))[1] == HEAD


async def test_schema_has_the_expected_columns_constraints_and_indexes(
    migrations_database: str,
) -> None:
    url = migrations_database
    await reset(url)
    await run_alembic(command.upgrade, url, "head")
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:

            def describe(sync_conn: object) -> dict[str, object]:
                insp = inspect(sync_conn)  # type: ignore[arg-type]
                return {
                    "columns": {c["name"]: c for c in insp.get_columns("users")},
                    "unique": {u["name"] for u in insp.get_unique_constraints("users")},
                    "checks": {c["name"] for c in insp.get_check_constraints("users")},
                    "pk": insp.get_pk_constraint("users")["name"],
                    "rate_index": {i["name"] for i in insp.get_indexes("rate_counters")},
                }

            info = await conn.run_sync(describe)
    finally:
        await engine.dispose()
    columns = info["columns"]
    assert set(columns) == {  # type: ignore[arg-type]
        "id", "email", "name", "password_hash", "role", "is_active", "created_at", "updated_at",
    }  # fmt: skip
    assert columns["created_at"]["type"].timezone is True  # type: ignore[index]
    assert columns["updated_at"]["type"].timezone is True  # type: ignore[index]
    assert info["unique"] == {"uq_users_email"}
    assert info["pk"] == "pk_users"
    assert info["checks"] == {
        "ck_users_email_normalized",
        "ck_users_email_length",
        "ck_users_name_length",
        "ck_users_role_valid",
    }
    assert "ix_rate_counters_window_start" in info["rate_index"]  # type: ignore[operator]


INSERT = text(
    "INSERT INTO users (email, name, password_hash, role) VALUES (:email, :name, 'h', :role)"
)


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"email": "Upper@Example.com", "name": "A", "role": "fan"}, "ck_users_email_normalized"),
        ({"email": " pad@example.com", "name": "A", "role": "fan"}, "ck_users_email_normalized"),
        ({"email": "ok@example.com", "name": "   ", "role": "fan"}, "ck_users_name_length"),
        ({"email": "ok@example.com", "name": "x" * 51, "role": "fan"}, None),  # varchar(50)
        ({"email": "ok@example.com", "name": "A", "role": "superuser"}, "ck_users_role_valid"),
        ({"email": "ok@example.com", "name": "A", "role": "ADMIN"}, "ck_users_role_valid"),
    ],
)
async def test_database_rejects_bad_rows(
    schema_engine: AsyncEngine, values: dict[str, str], constraint: str | None
) -> None:
    with pytest.raises((IntegrityError, DBAPIError)) as caught:
        async with schema_engine.begin() as conn:
            await conn.execute(INSERT, values)
    if constraint:
        assert constraint in str(caught.value)


async def test_database_enforces_unique_email(schema_engine: AsyncEngine) -> None:
    values = {"email": "same@example.com", "name": "A", "role": "fan"}
    async with schema_engine.begin() as conn:
        await conn.execute(INSERT, values)
    with pytest.raises(IntegrityError, match="uq_users_email"):
        async with schema_engine.begin() as conn:
            await conn.execute(INSERT, values)


async def test_new_rows_get_uuid_ids_defaults_and_utc_timestamps(
    schema_engine: AsyncEngine,
) -> None:
    async with schema_engine.begin() as conn:
        await conn.execute(INSERT, {"email": "d@example.com", "name": "D", "role": "fan"})
        row = (await conn.execute(text("SELECT id, role, is_active, created_at FROM users"))).one()
    assert isinstance(row.id, uuid.UUID)
    assert row.role == "fan"
    assert row.is_active is True
    assert row.created_at.utcoffset() is not None


async def test_failed_transaction_leaves_no_partial_user(schema_engine: AsyncEngine) -> None:
    with pytest.raises(RuntimeError):
        async with schema_engine.begin() as conn:
            await conn.execute(INSERT, {"email": "tmp@example.com", "name": "T", "role": "fan"})
            raise RuntimeError("abort")
    async with schema_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM users")) == 0


async def test_accounts_and_tokens_survive_an_application_restart(
    schema_engine: AsyncEngine, schema_database: str
) -> None:
    async with running_app(schema_database) as first:
        issued = (await signup(first.client)).json()["token"]

    async with running_app(schema_database) as second:  # a fresh app object, same database
        assert (await login(second.client)).status_code == 200
        me = await second.client.get("/api/auth/me", headers=bearer(issued))
        assert me.status_code == 200  # same JWT secret, same user row


async def test_concurrent_signups_across_two_app_instances_make_one_user(
    schema_engine: AsyncEngine, schema_database: str
) -> None:
    async with running_app(schema_database) as a, running_app(schema_database) as b:
        results = await asyncio.gather(
            *(signup((a if n % 2 else b).client, email="two@example.com") for n in range(10))
        )
    assert [r.status_code for r in results].count(201) == 1
    async with schema_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM users")) == 1
