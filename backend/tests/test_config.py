import pytest
from pydantic import ValidationError

from krikbuzz.config import Settings

URL = "postgresql+asyncpg://u:p@localhost:5432/db"


def build(**values: object) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_database_url_is_required() -> None:
    with pytest.raises(ValidationError):
        build()


def test_defaults_are_safe() -> None:
    settings = build(database_url=URL)
    assert settings.event_bus == "local"
    assert settings.redis_url is None
    assert settings.cors_allowed_origins == []
    assert not settings.is_production


@pytest.mark.parametrize("url", ["postgresql://u:p@h/db", "mysql+aiomysql://u:p@h/db", "not a url"])
def test_rejects_non_asyncpg_database_urls(url: str) -> None:
    with pytest.raises(ValidationError) as info:
        build(database_url=url)
    assert "p@h" not in str(info.value)  # the URL (and any password) is not echoed back


def test_redis_url_required_in_distributed_mode() -> None:
    with pytest.raises(ValidationError):
        build(database_url=URL, event_bus="redis")
    ok = build(database_url=URL, event_bus="redis", redis_url="redis://localhost:6379/0")
    assert ok.event_bus == "redis"


def test_rejects_bad_redis_scheme() -> None:
    with pytest.raises(ValidationError):
        build(database_url=URL, event_bus="redis", redis_url="http://localhost")


def test_cors_origins_parse_from_comma_separated_string() -> None:
    settings = build(database_url=URL, cors_allowed_origins="http://a.test, http://b.test ,")
    assert settings.cors_allowed_origins == ["http://a.test", "http://b.test"]


def test_cors_wildcard_is_rejected() -> None:
    with pytest.raises(ValidationError):
        build(database_url=URL, cors_allowed_origins="*")


def test_environment_variables_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET", "Env-Test-Key-7pQ2mX9vL4nB8tR1yW6hD3sJ5aE0uK")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.is_production
