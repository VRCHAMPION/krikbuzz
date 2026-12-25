import json
import logging

import pytest

from krikbuzz.app.observability.logging import JsonFormatter, request_id_var, scrub
from krikbuzz.main import create_app
from tests.conftest import make_settings


async def test_lifespan_creates_and_releases_resources() -> None:
    app = create_app(make_settings())
    async with app.router.lifespan_context(app):
        probe = app.state.readiness
        assert not probe.draining
        assert app.state.redis is None  # single-instance mode never touches Redis
    assert probe.draining  # readiness turns 503 as soon as shutdown begins
    assert await probe.is_ready() is False


async def test_redis_client_is_created_only_in_distributed_mode() -> None:
    settings = make_settings(event_bus="redis", redis_url="redis://127.0.0.1:1/0")
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        assert app.state.redis is not None  # created lazily; Redis need not be running to start


async def test_unreachable_redis_reports_degraded_without_blocking_postgres_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def db_ok(_engine: object, _timeout_s: float) -> bool:
        return True

    monkeypatch.setattr("krikbuzz.app.readiness.check_database", db_ok)
    settings = make_settings(
        event_bus="redis", redis_url="redis://127.0.0.1:1/0", ready_timeout_s=1.0
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        assert await app.state.readiness.is_ready() is True
        assert await app.state.readiness.redis_status() is False


def _record(message: str, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("t", logging.INFO, __file__, 1, message, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_logs_redact_sensitive_fields_and_url_credentials() -> None:
    token = request_id_var.set("req-abc12345")
    try:
        record = _record(
            "connect postgresql://user:hunter2@db/x", authorization="Bearer abc", status=200
        )
        record.request_id = request_id_var.get()
        line = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert line["authorization"] == "***"
    assert line["status"] == 200
    assert line["request_id"] == "req-abc12345"
    assert "hunter2" not in json.dumps(line)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("redis://:pw@h:6379", "redis://:***@h:6379"), ("pg://u:pw@h/db", "pg://u:***@h/db")],
)
def test_scrub(raw: str, expected: str) -> None:
    assert scrub(raw) == expected
