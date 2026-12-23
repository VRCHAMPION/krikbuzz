"""Helpers for the authentication tests: a running app on the migrated test database."""

import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from krikbuzz.api.deps import require_admin, require_fan_or_admin
from krikbuzz.app.auth.service import AuthenticatedUser
from krikbuzz.main import create_app
from tests.conftest import TEST_JWT_SECRET, make_settings

PASSWORD = f"test-{secrets.token_urlsafe(12)}"
FAST_HASHING = {
    "argon2_memory_cost_kib": 8192,
    "argon2_time_cost": 1,
    "argon2_parallelism": 1,
}


@dataclass
class Running:
    app: FastAPI
    client: httpx.AsyncClient


@asynccontextmanager
async def running_app(database_url: str, **overrides: object) -> AsyncIterator[Running]:
    settings = make_settings(
        database_url=database_url, jwt_secret=TEST_JWT_SECRET, **{**FAST_HASHING, **overrides}
    )
    app = create_app(settings)

    # Isolated routes used only to exercise the authorization dependencies.
    @app.get("/_t/fan")
    async def fan_route(
        user: Annotated[AuthenticatedUser, Depends(require_fan_or_admin)],
    ) -> dict[str, str]:
        return {"role": user.role}

    @app.get("/_t/admin")
    async def admin_route(
        user: Annotated[AuthenticatedUser, Depends(require_admin)],
    ) -> dict[str, str]:
        return {"role": user.role}

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield Running(app, client)


async def signup(
    client: httpx.AsyncClient,
    email: str = "fan@example.com",
    password: str = PASSWORD,
    name: str = "Example Fan",
    **extra: Any,
) -> httpx.Response:
    return await client.post(
        "/api/auth/signup", json={"email": email, "password": password, "name": name, **extra}
    )


async def login(
    client: httpx.AsyncClient, email: str = "fan@example.com", password: str = PASSWORD
) -> httpx.Response:
    return await client.post("/api/auth/login", json={"email": email, "password": password})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def fan_token(client: httpx.AsyncClient, email: str = "fan@example.com") -> tuple[str, str]:
    """Sign a fan up and return (token, user id)."""
    response = await signup(client, email=email)
    assert response.status_code == 201, response.text
    body = response.json()
    return body["token"], body["user"]["id"]


def make_token(
    user_id: str | uuid.UUID | None = None,
    *,
    secret: str = TEST_JWT_SECRET,
    algorithm: str = "HS256",
    expires_in: timedelta = timedelta(hours=1),
    drop: tuple[str, ...] = (),
    **overrides: object,
) -> str:
    now = datetime.now(UTC)
    claims: dict[str, object] = {
        "sub": str(user_id or uuid.uuid4()),
        "iss": "krikbuzz",
        "aud": "krikbuzz-web",
        "iat": now,
        "exp": now + expires_in,
        **overrides,
    }
    for name in drop:
        claims.pop(name)
    return jwt.encode(claims, secret, algorithm=algorithm)


async def set_user(engine: AsyncEngine, user_id: str, **columns: object) -> None:
    assignments = ", ".join(f"{name} = :{name}" for name in columns)
    async with engine.begin() as conn:
        await conn.execute(
            text(f"UPDATE users SET {assignments} WHERE id = CAST(:uid AS uuid)"),  # noqa: S608
            {"uid": user_id, **columns},
        )
