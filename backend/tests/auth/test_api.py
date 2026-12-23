"""Signup, login, /me, authorization and rate limiting against a migrated PostgreSQL."""

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.auth.helpers import (
    PASSWORD,
    Running,
    bearer,
    fan_token,
    login,
    make_token,
    running_app,
    set_user,
    signup,
)

# ------------------------------------------------------------------- signup


async def test_signup_returns_token_and_fan_user(running: Running) -> None:
    response = await signup(running.client, email="  New.Fan@Example.com ", name="  Asha ")
    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"token", "user"}
    assert set(body["user"]) == {"id", "email", "name", "role"}
    assert body["user"]["email"] == "new.fan@example.com"
    assert body["user"]["name"] == "Asha"
    assert body["user"]["role"] == "fan"
    uuid.UUID(body["user"]["id"])
    assert response.headers["cache-control"] == "no-store"
    assert "password" not in response.text


@pytest.mark.parametrize("extra", [{"role": "admin"}, {"isAdmin": True}, {"is_active": False}])
async def test_signup_cannot_choose_privileged_fields(
    running: Running, extra: dict[str, object]
) -> None:
    response = await signup(running.client, **extra)
    assert response.status_code == 201
    assert response.json()["user"]["role"] == "fan"


async def test_duplicate_email_is_a_conflict_case_insensitively(running: Running) -> None:
    assert (await signup(running.client, email="dup@example.com")).status_code == 201
    again = await signup(running.client, email="DUP@example.com")
    assert again.status_code == 409
    assert again.json()["code"] == "EMAIL_TAKEN"


async def test_concurrent_signups_create_exactly_one_user(
    running: Running, schema_engine: AsyncEngine
) -> None:
    results = await asyncio.gather(
        *(signup(running.client, email="race@example.com") for _ in range(8))
    )
    assert sorted(r.status_code for r in results).count(201) == 1
    assert {r.status_code for r in results} <= {201, 409}
    async with schema_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM users")) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"email": "a@example.com", "name": "A"},
        {"email": "not-an-email", "password": PASSWORD, "name": "A"},
        {"email": "a@example.com", "password": "short", "name": "A"},
        {"email": "a@example.com", "password": "x" * 129, "name": "A"},
        {"email": "a@example.com", "password": PASSWORD, "name": ""},
        {"email": "a@example.com", "password": PASSWORD, "name": "x" * 51},
        {"email": 5, "password": PASSWORD, "name": "A"},
        {"email": "a@example.com", "password": None, "name": "A"},
    ],
)
async def test_invalid_signup_is_a_safe_400(running: Running, payload: dict[str, object]) -> None:
    response = await running.client.post("/api/auth/signup", json=payload)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert PASSWORD not in response.text


async def test_malformed_json_is_a_400(running: Running) -> None:
    response = await running.client.post(
        "/api/auth/signup", content=b"{nope", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400


async def test_oversized_body_is_rejected(running: Running) -> None:
    response = await signup(running.client, name="x" * 20_000)
    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"


async def test_password_is_stored_only_as_an_argon2id_hash(
    running: Running, schema_engine: AsyncEngine
) -> None:
    await signup(running.client)
    async with schema_engine.connect() as conn:
        stored = await conn.scalar(text("SELECT password_hash FROM users"))
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored


# -------------------------------------------------------------------- login


async def test_login_returns_token_and_user(running: Running) -> None:
    await signup(running.client, email="Me@Example.com")
    response = await login(running.client, email=" ME@example.COM ")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"token", "user"}
    assert body["user"]["email"] == "me@example.com"
    assert body["user"]["role"] == "fan"


async def test_wrong_password_and_unknown_email_look_identical(running: Running) -> None:
    await signup(running.client)
    wrong = await login(running.client, password="not the password")
    unknown = await login(running.client, email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["code"] == "INVALID_CREDENTIALS"


async def test_login_with_garbage_inputs_is_401_not_500(running: Running) -> None:
    for email in ("", "not an email", "x" * 5000):
        response = await login(running.client, email=email)
        assert response.status_code in (400, 401)
        assert response.status_code != 500


async def test_disabled_account_cannot_log_in(running: Running, schema_engine: AsyncEngine) -> None:
    _, user_id = await fan_token(running.client)
    await set_user(schema_engine, user_id, is_active=False)
    response = await login(running.client)
    assert response.status_code == 403
    assert response.json()["code"] == "ACCOUNT_DISABLED"


async def test_login_rehashes_passwords_made_with_old_parameters(
    running: Running, schema_engine: AsyncEngine
) -> None:
    await signup(running.client)
    from argon2 import PasswordHasher, Type

    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, type=Type.ID).hash(PASSWORD)
    async with schema_engine.begin() as conn:
        await conn.execute(text("UPDATE users SET password_hash = :h"), {"h": weak})
    assert (await login(running.client)).status_code == 200
    async with schema_engine.connect() as conn:
        upgraded = await conn.scalar(text("SELECT password_hash FROM users"))
    assert upgraded != weak
    assert "m=8192" in upgraded
    assert (await login(running.client)).status_code == 200


async def test_corrupt_stored_hash_is_a_normal_login_failure(
    running: Running, schema_engine: AsyncEngine
) -> None:
    await signup(running.client)
    async with schema_engine.begin() as conn:
        await conn.execute(text("UPDATE users SET password_hash = 'garbage'"))
    response = await login(running.client)
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_CREDENTIALS"


# ----------------------------------------------------------------------- me


async def test_me_returns_the_current_user(running: Running) -> None:
    token, user_id = await fan_token(running.client)
    response = await running.client.get("/api/auth/me", headers=bearer(token))
    assert response.status_code == 200
    assert response.json()["user"]["id"] == user_id
    assert response.headers["cache-control"] == "no-store"


async def test_token_from_login_works_too(running: Running) -> None:
    await signup(running.client)
    token = (await login(running.client)).json()["token"]
    assert (await running.client.get("/api/auth/me", headers=bearer(token))).status_code == 200


# ------------------------------------------------------------ token rejection


async def test_missing_credentials_is_401(running: Running) -> None:
    response = await running.client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTHENTICATION_REQUIRED"
    assert response.headers["www-authenticate"].startswith("Bearer")


@pytest.mark.parametrize("header", ["Basic abc", "Bearer", "Bearer ", "token abc", "abc"])
async def test_wrong_scheme_or_empty_token_is_401(running: Running, header: str) -> None:
    response = await running.client.get("/api/auth/me", headers={"Authorization": header})
    assert response.status_code == 401


async def test_malformed_and_forged_tokens_are_401(
    running: Running, schema_engine: AsyncEngine
) -> None:
    _, user_id = await fan_token(running.client)
    bad = [
        "garbage",
        make_token(user_id, secret="y" * 40),
        make_token(user_id, algorithm="HS512"),
        make_token(user_id, iss="evil"),
        make_token(user_id, aud="evil"),
        make_token(user_id, drop=("exp",)),
        make_token(user_id, drop=("sub",)),
        make_token(user_id, sub="42"),
    ]
    for token in bad:
        response = await running.client.get("/api/auth/me", headers=bearer(token))
        assert response.status_code == 401, token
        assert response.json()["code"] == "TOKEN_INVALID"


async def test_expired_token_says_so(running: Running) -> None:
    _, user_id = await fan_token(running.client)
    token = make_token(user_id, expires_in=timedelta(seconds=-60))
    response = await running.client.get("/api/auth/me", headers=bearer(token))
    assert response.status_code == 401
    assert response.json()["code"] == "TOKEN_EXPIRED"


async def test_token_for_unknown_user_is_401(running: Running) -> None:
    response = await running.client.get("/api/auth/me", headers=bearer(make_token()))
    assert response.status_code == 401
    assert response.json()["code"] == "TOKEN_INVALID"


async def test_disabled_user_loses_access_immediately(
    running: Running, schema_engine: AsyncEngine
) -> None:
    token, user_id = await fan_token(running.client)
    await set_user(schema_engine, user_id, is_active=False)
    response = await running.client.get("/api/auth/me", headers=bearer(token))
    assert response.status_code == 401
    assert response.json()["code"] == "ACCOUNT_DISABLED"


# ---------------------------------------------------------------------- RBAC


async def test_protected_routes_require_authentication(running: Running) -> None:
    for path in ("/_t/fan", "/_t/admin"):
        assert (await running.client.get(path)).status_code == 401


async def test_fan_may_use_fan_routes_but_not_admin_routes(running: Running) -> None:
    token, _ = await fan_token(running.client)
    assert (await running.client.get("/_t/fan", headers=bearer(token))).status_code == 200
    forbidden = await running.client.get("/_t/admin", headers=bearer(token))
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "FORBIDDEN"


async def test_admin_may_use_both(running: Running, schema_engine: AsyncEngine) -> None:
    token, user_id = await fan_token(running.client)
    await set_user(schema_engine, user_id, role="admin")
    # the role comes from the database, so the old token is already an admin token
    assert (await running.client.get("/_t/admin", headers=bearer(token))).json() == {
        "role": "admin"
    }
    assert (await running.client.get("/_t/fan", headers=bearer(token))).status_code == 200


async def test_role_demotion_takes_effect_immediately(
    running: Running, schema_engine: AsyncEngine
) -> None:
    token, user_id = await fan_token(running.client)
    await set_user(schema_engine, user_id, role="admin")
    assert (await running.client.get("/_t/admin", headers=bearer(token))).status_code == 200
    await set_user(schema_engine, user_id, role="fan")
    assert (await running.client.get("/_t/admin", headers=bearer(token))).status_code == 403


async def test_a_role_claim_in_the_token_is_not_trusted(running: Running) -> None:
    _, user_id = await fan_token(running.client)
    token = make_token(user_id, role="admin")
    assert (await running.client.get("/_t/admin", headers=bearer(token))).status_code == 403


# ------------------------------------------------------------- rate limiting


async def test_repeated_failed_logins_are_limited_with_retry_after(
    schema_engine: AsyncEngine, schema_database: str
) -> None:
    async with running_app(schema_database, login_max_per_email_and_ip=3) as app:
        await signup(app.client)
        statuses = [
            (await login(app.client, password="wrong-password")).status_code for _ in range(5)
        ]
        assert statuses == [401, 401, 401, 429, 429]
        blocked = await login(app.client, password="wrong-password")
        assert blocked.json()["code"] == "RATE_LIMITED"
        assert int(blocked.headers["retry-after"]) > 0
        # even the right password is refused while the limit holds
        assert (await login(app.client)).status_code == 429


async def test_successful_logins_do_not_use_up_the_limit(
    schema_engine: AsyncEngine, schema_database: str
) -> None:
    async with running_app(schema_database, login_max_per_email_and_ip=3) as app:
        await signup(app.client)
        for _ in range(10):
            assert (await login(app.client)).status_code == 200


async def test_per_account_limit_applies_across_clients(
    schema_engine: AsyncEngine, schema_database: str
) -> None:
    async with running_app(
        schema_database,
        login_max_per_email_and_ip=100,
        login_max_per_email=4,
        trusted_proxies=["127.0.0.1"],
    ) as app:
        await signup(app.client)
        statuses = []
        for n in range(6):
            r = await app.client.post(
                "/api/auth/login",
                json={"email": "fan@example.com", "password": "wrong-password"},
                headers={"X-Forwarded-For": f"198.51.100.{n}"},
            )
            statuses.append(r.status_code)
        assert 429 in statuses


async def test_spoofed_forwarded_for_does_not_dodge_the_limit(
    schema_engine: AsyncEngine, schema_database: str
) -> None:
    async with running_app(
        schema_database, login_max_per_email_and_ip=2
    ) as app:  # no trusted proxies
        await signup(app.client)
        statuses = []
        for n in range(4):
            r = await app.client.post(
                "/api/auth/login",
                json={"email": "fan@example.com", "password": "wrong-password"},
                headers={"X-Forwarded-For": f"203.0.113.{n}"},
            )
            statuses.append(r.status_code)
        assert statuses == [401, 401, 429, 429]


async def test_concurrent_guesses_cannot_exceed_the_limit(
    schema_engine: AsyncEngine, schema_database: str
) -> None:
    async with running_app(schema_database, login_max_per_email_and_ip=5) as app:
        await signup(app.client)
        results = await asyncio.gather(
            *(login(app.client, password="wrong-password") for _ in range(20))
        )
        codes = [r.status_code for r in results]
        assert codes.count(401) == 5
        assert codes.count(429) == 15


async def test_signup_is_rate_limited_per_client(
    schema_engine: AsyncEngine, schema_database: str
) -> None:
    async with running_app(schema_database, signup_max_per_ip=2) as app:
        codes = [
            (await signup(app.client, email=f"u{n}@example.com")).status_code for n in range(4)
        ]
        assert codes == [201, 201, 429, 429]


async def test_limits_expire_so_nobody_is_locked_out_forever(
    schema_engine: AsyncEngine, schema_database: str
) -> None:
    async with running_app(schema_database, login_max_per_email_and_ip=1, login_window_s=1) as app:
        await signup(app.client)
        await login(app.client, password="wrong-password")
        assert (await login(app.client)).status_code == 429
        await asyncio.sleep(2.2)
        assert (await login(app.client)).status_code == 200


# --------------------------------------------------------------- availability


def test_database_outage_maps_to_a_safe_503() -> None:
    import asyncio

    from sqlalchemy.exc import OperationalError

    from krikbuzz.api.errors import _database_unavailable

    response = asyncio.run(
        _database_unavailable(None, OperationalError("x", {}, Exception("boom")))  # type: ignore[arg-type]
    )
    assert response.status_code == 503
    assert b"boom" not in response.body
