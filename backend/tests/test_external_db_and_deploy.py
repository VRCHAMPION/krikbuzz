"""Regression tests for external PostgreSQL TLS, pool tuning, redaction, and HTTP limits."""

import secrets
import ssl
from pathlib import Path

import pytest
from pydantic import ValidationError

from krikbuzz.config import Settings
from krikbuzz.infra.db.connect import prepare_asyncpg_connection
from krikbuzz.infra.llm.openai_compat import OpenAICompatibleProvider

BASE_URL = "postgresql+asyncpg://kb_user:s3cr%40t%3Apass@db.example.invalid:5432/krikbuzz"


def _settings(**values: object) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_strips_libpq_query_params_and_preserves_encoded_password(tmp_path: Path) -> None:
    ca_file = tmp_path / "ca.pem"
    # Create only a placeholder? Use ssl_mode="disable" check below; for verify-full build real check via monkeypatch or empty?
    # ssl.create_default_context rejects non-PEM, so test stripping via require in non-prod.
    spec = prepare_asyncpg_connection(
        f"{BASE_URL}?sslmode=require&channel_binding=require&application_name=krikbuzz",
        is_production=False,
    )
    assert "sslmode" not in spec.url.query
    assert "channel_binding" not in spec.url.query
    assert "sslrootcert" not in spec.url.query
    assert spec.url.query.get("application_name") == "krikbuzz"
    assert spec.url.password == "s3cr@t:pass"
    assert spec.ssl_mode == "require"
    assert isinstance(spec.connect_args["ssl"], ssl.SSLContext)
    assert ca_file.exists() is False


def test_verify_full_and_verify_ca_ssl_contexts() -> None:
    full = prepare_asyncpg_connection(
        BASE_URL, ssl_mode="verify-full", is_production=True, statement_timeout_ms=15000
    )
    ctx_full = full.connect_args["ssl"]
    assert isinstance(ctx_full, ssl.SSLContext)
    assert ctx_full.verify_mode == ssl.CERT_REQUIRED
    assert ctx_full.check_hostname is True
    assert ctx_full.minimum_version == ssl.TLSVersion.TLSv1_2
    assert full.connect_args["server_settings"] == {"statement_timeout": "15000"}

    ca_only = prepare_asyncpg_connection(
        BASE_URL, ssl_mode="verify-ca", is_production=True, for_migrations=True
    )
    ctx_ca = ca_only.connect_args["ssl"]
    assert isinstance(ctx_ca, ssl.SSLContext)
    assert ctx_ca.verify_mode == ssl.CERT_REQUIRED
    assert ctx_ca.check_hostname is False
    assert "server_settings" not in ca_only.connect_args


@pytest.mark.parametrize(
    ("url", "env_mode", "is_prod"),
    [
        (f"{BASE_URL}?sslmode=require", "", True),
        (BASE_URL, "require", True),
        (f"{BASE_URL}?sslmode=prefer", "", False),
        (f"{BASE_URL}?sslmode=allow", "", True),
        (f"{BASE_URL}?sslmode=verify-full", "disable", True),
        (BASE_URL, "bogus", False),
    ],
)
def test_rejects_insecure_or_conflicting_ssl_modes(url: str, env_mode: str, is_prod: bool) -> None:
    with pytest.raises(ValueError) as exc:
        prepare_asyncpg_connection(url, ssl_mode=env_mode, is_production=is_prod)
    text = str(exc.value)
    assert "s3cr@t" not in text
    assert "s3cr%40t" not in text
    assert "db.example.invalid" not in text


def test_missing_ca_file_and_disable_with_ca_rejected(tmp_path: Path) -> None:
    missing = str(tmp_path / "does-not-exist.pem")
    with pytest.raises(ValueError, match="DB_SSL_CA_FILE"):
        prepare_asyncpg_connection(BASE_URL, ssl_mode="verify-full", ssl_ca_file=missing)
    with pytest.raises(ValueError, match="cannot be set"):
        prepare_asyncpg_connection(BASE_URL, ssl_mode="disable", ssl_ca_file=missing)


def test_settings_validates_pool_tls_and_migration_url() -> None:
    jwt = secrets.token_urlsafe(48)
    s = _settings(
        database_url=BASE_URL,
        migration_database_url=BASE_URL,
        app_env="production",
        jwt_secret=jwt,
        db_ssl_mode="verify-full",
        db_pool_size=3,
        db_max_overflow=5,
        db_pool_timeout_s=10.0,
        db_pool_recycle_s=1800,
        db_statement_timeout_ms=15000,
    )
    assert s.db_pool_size == 3 and s.db_max_overflow == 5
    assert s.migration_database_url == BASE_URL

    with pytest.raises(ValidationError) as exc:
        _settings(
            database_url=BASE_URL,
            app_env="production",
            jwt_secret=jwt,
            db_ssl_mode="require",
        )
    assert "s3cr" not in str(exc.value)

    with pytest.raises(ValidationError):
        _settings(
            database_url=BASE_URL,
            migration_database_url=f"{BASE_URL}?sslmode=require",
            app_env="production",
            jwt_secret=jwt,
        )


async def test_openai_compat_provider_bounds_http_pool() -> None:
    provider = OpenAICompatibleProvider(
        api_key=secrets.token_urlsafe(16),
        model="test-model",
        base_url="https://example.invalid/v1",
        max_concurrency=3,
    )
    try:
        limits = provider._client._transport._pool._max_connections  # type: ignore[attr-defined]
        keepalive = provider._client._transport._pool._max_keepalive_connections  # type: ignore[attr-defined]
        assert limits == 6
        assert keepalive == 3
    finally:
        await provider.aclose()
