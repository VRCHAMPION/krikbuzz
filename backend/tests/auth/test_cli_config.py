"""Admin CLI and authentication settings."""

import io
import sys

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from krikbuzz import cli
from krikbuzz.app.auth import validation
from tests.auth.helpers import FAST_HASHING, PASSWORD, bearer, login, running_app, signup
from tests.conftest import TEST_JWT_SECRET, make_settings

# ------------------------------------------------------------------- config


def test_production_refuses_to_start_without_a_secret() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        make_settings(app_env="production", jwt_secret=None)


def test_blank_secret_counts_as_missing_in_production() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        make_settings(app_env="production", jwt_secret="")


def test_short_or_weak_secrets_are_rejected() -> None:
    for weak in ("short", "a" * 40, "changeme" * 5):
        with pytest.raises(ValidationError):
            make_settings(jwt_secret=weak)


def test_production_accepts_a_strong_secret() -> None:
    settings = make_settings(app_env="production", jwt_secret=TEST_JWT_SECRET)
    assert settings.jwt_secret is not None
    assert settings.jwt_secret.get_secret_value() == TEST_JWT_SECRET
    assert TEST_JWT_SECRET not in repr(settings)


def test_development_without_a_secret_gets_a_random_one_per_process() -> None:
    from krikbuzz.main import create_app

    one = create_app(make_settings(jwt_secret=None))
    two = create_app(make_settings(jwt_secret=None))
    assert one.state.tokens is not two.state.tokens
    token = one.state.tokens.issue(__import__("uuid").uuid4()).token
    with pytest.raises(Exception):  # noqa: B017 - TokenError: signed with a different key
        two.state.tokens.verify(token)


def test_trusted_proxies_must_be_networks() -> None:
    with pytest.raises(ValidationError):
        make_settings(trusted_proxies=["not-a-network"])


# ---------------------------------------------------------------------- CLI


def run_cli(monkeypatch: pytest.MonkeyPatch, database_url: str, *args: str, stdin: str = "") -> int:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    for name, value in {
        "ARGON2_MEMORY_COST_KIB": "8192",
        "ARGON2_TIME_COST": "1",
        "ARGON2_PARALLELISM": "1",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    from krikbuzz.config import get_settings

    get_settings.cache_clear()
    try:
        return cli.main(list(args))
    finally:
        get_settings.cache_clear()


async def test_create_admin_then_login_as_admin(
    schema_engine: AsyncEngine, schema_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    code = await __import__("asyncio").to_thread(
        run_cli,
        monkeypatch,
        schema_database,
        "create-admin", "--email", "Boss@Example.com", "--name", "Boss", "--password-stdin",
        stdin=PASSWORD + "\n",
    )  # fmt: skip
    assert code == 0
    async with running_app(schema_database) as app:
        response = await login(app.client, email="boss@example.com")
        assert response.status_code == 200
        assert response.json()["user"]["role"] == "admin"
        token = response.json()["token"]
        assert (await app.client.get("/_t/admin", headers=bearer(token))).status_code == 200


async def test_create_admin_twice_changes_nothing(
    schema_engine: AsyncEngine, schema_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    args = ("create-admin", "--email", "boss@example.com", "--name", "Boss", "--password-stdin")
    assert (
        await asyncio.to_thread(run_cli, monkeypatch, schema_database, *args, stdin=PASSWORD + "\n")
        == 0
    )
    async with schema_engine.connect() as conn:
        before = await conn.scalar(text("SELECT password_hash FROM users"))
    assert (
        await asyncio.to_thread(
            run_cli, monkeypatch, schema_database, *args, stdin="another pass 1\n"
        )
        == 0
    )
    async with schema_engine.connect() as conn:
        assert await conn.scalar(text("SELECT password_hash FROM users")) == before
        assert await conn.scalar(text("SELECT count(*) FROM users")) == 1


async def test_existing_fan_needs_explicit_promotion(
    schema_engine: AsyncEngine, schema_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    async with running_app(schema_database) as app:
        await signup(app.client, email="fan@example.com")
    args = ("create-admin", "--email", "fan@example.com", "--name", "Fan", "--password-stdin")
    assert (
        await asyncio.to_thread(run_cli, monkeypatch, schema_database, *args, stdin=PASSWORD) == 2
    )
    async with schema_engine.connect() as conn:
        assert await conn.scalar(text("SELECT role FROM users")) == "fan"
    assert await asyncio.to_thread(run_cli, monkeypatch, schema_database, *args, "--promote") == 0
    async with schema_engine.connect() as conn:
        assert await conn.scalar(text("SELECT role FROM users")) == "admin"
    async with running_app(schema_database) as app:  # the password still works
        assert (await login(app.client, email="fan@example.com")).status_code == 200


def test_cli_rejects_weak_passwords_and_bad_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("short\n"))
    with pytest.raises(SystemExit, match="Invalid password"):
        cli._read_password(True)
    with pytest.raises(SystemExit, match="Invalid input"):
        cli.main(["create-admin", "--email", "nope", "--name", "X", "--password-stdin"])


def test_cli_has_no_password_argument() -> None:
    with pytest.raises(SystemExit):
        cli.main(["create-admin", "--email", "a@example.com", "--name", "A", "--password", "x"])


def test_cli_needs_a_terminal_or_the_stdin_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    with pytest.raises(SystemExit, match="password-stdin"):
        cli._read_password(False)


def test_generate_secret_is_strong_and_passes_the_settings_check(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["generate-secret"]) == 0
    secret = capsys.readouterr().out.strip()
    assert len(secret) >= 43
    make_settings(app_env="production", jwt_secret=secret, **FAST_HASHING)


def test_public_api_has_no_admin_signup_route() -> None:
    from krikbuzz.main import create_app

    paths = {
        getattr(route, "path", "")
        for route in create_app(make_settings(jwt_secret=TEST_JWT_SECRET)).routes
    }
    assert not any("admin" in path for path in paths)
    assert validation.normalize_email("a@example.com")  # keeps the import honest
