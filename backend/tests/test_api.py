"""HTTP contract tests that need no running services."""

from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from fastapi import FastAPI
from pydantic import BaseModel

from krikbuzz.errors import AppError
from krikbuzz.main import create_app
from tests.conftest import make_settings


class FakeProbe:
    def __init__(self, ready: bool) -> None:
        self.ready = ready

    async def is_ready(self) -> bool:
        return self.ready


class Payload(BaseModel):
    password: str
    count: int


def build_app(**overrides: object) -> FastAPI:
    app = create_app(make_settings(**overrides))
    app.state.readiness = FakeProbe(True)

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret-connection-string postgresql://user:hunter2@db/x")

    @app.get("/app-error")
    async def app_error() -> None:
        raise AppError("Nope", code="NOPE", status_code=409)

    @app.post("/validate")
    async def validate(payload: Payload) -> Payload:
        return payload

    return app


def client_for(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(build_app()) as c:
        yield c


async def test_health_returns_the_exact_organizer_body(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200
    assert response.content == b'{"status":"ok"}'
    assert response.headers["content-type"] == "application/json"


async def test_health_does_not_depend_on_readiness() -> None:
    app = build_app()
    app.state.readiness = FakeProbe(False)
    async with client_for(app) as client:
        assert (await client.get("/api/health")).content == b'{"status":"ok"}'


async def test_ready_returns_200_when_ready(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/ready")
    assert response.status_code == 200
    assert response.json() == {"ready": True}


async def test_ready_returns_503_when_not_ready() -> None:
    app = build_app()
    app.state.readiness = FakeProbe(False)
    async with client_for(app) as client:
        response = await client.get("/api/ready")
    assert response.status_code == 503
    assert response.json() == {"ready": False}


async def test_ready_reports_503_when_the_database_is_unreachable() -> None:
    """Real probe against a closed port: no infrastructure detail may leak."""
    app = create_app(
        make_settings(
            database_url="postgresql+asyncpg://u:secretpw@127.0.0.1:1/x", ready_timeout_s=1.0
        )
    )
    async with app.router.lifespan_context(app), client_for(app) as client:
        response = await client.get("/api/ready")
    assert response.status_code == 503
    assert response.json() == {"ready": False}
    assert "secretpw" not in response.text


async def test_unhandled_errors_return_a_generic_500(client: httpx.AsyncClient) -> None:
    response = await client.get("/boom")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error", "code": "INTERNAL_ERROR"}
    assert "hunter2" not in response.text
    assert "x-request-id" in response.headers


async def test_app_errors_use_the_envelope(client: httpx.AsyncClient) -> None:
    response = await client.get("/app-error")
    assert response.status_code == 409
    assert response.json() == {"detail": "Nope", "code": "NOPE"}


async def test_unknown_routes_use_the_envelope(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found", "code": "NOT_FOUND"}


async def test_validation_errors_are_400_and_do_not_echo_values(client: httpx.AsyncClient) -> None:
    response = await client.post("/validate", json={"password": "hunter2", "count": "many"})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert "count" in body["detail"]
    assert "hunter2" not in response.text


async def test_request_id_is_generated_and_echoed(client: httpx.AsyncClient) -> None:
    generated = (await client.get("/api/health")).headers["x-request-id"]
    assert len(generated) == 32
    echoed = await client.get("/api/health", headers={"X-Request-ID": "trace-12345678"})
    assert echoed.headers["x-request-id"] == "trace-12345678"


async def test_unsafe_request_ids_are_replaced(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health", headers={"X-Request-ID": "bad id\twith spaces"})
    assert response.headers["x-request-id"] != "bad id\twith spaces"


async def test_cors_allows_only_configured_origins() -> None:
    app = build_app(cors_allowed_origins="http://allowed.test")
    async with client_for(app) as client:
        ok = await client.get("/api/health", headers={"Origin": "http://allowed.test"})
        other = await client.get("/api/health", headers={"Origin": "http://evil.test"})
    assert ok.headers["access-control-allow-origin"] == "http://allowed.test"
    assert "access-control-allow-origin" not in other.headers


async def test_docs_are_disabled_in_production() -> None:
    async with client_for(
        build_app(app_env="production", jwt_secret="Prod-Secret-9fK2xQ7LmZ4vB8nR1tYw6HdC3sJ5aE0u")
    ) as client:
        assert (await client.get("/api/openapi.json")).status_code == 404
    async with client_for(build_app()) as client:
        assert (await client.get("/api/openapi.json")).status_code == 200
