"""Environment-based application settings, validated at startup."""

import ipaddress
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    """Typed configuration. Values come from the environment or a local `.env` file."""

    # `.env` is read from the backend directory or the repository root; missing files are ignored.
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,  # startup errors must never print a database password
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"

    # Required: there is deliberately no default, so a missing database fails at startup.
    database_url: str
    # Optional higher-privilege URL used only by Alembic migrations.
    migration_database_url: str | None = None
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    db_pool_timeout_s: float = Field(default=10.0, gt=0, le=60)
    db_pool_recycle_s: int = Field(default=1800, ge=60, le=86400)
    db_connect_timeout_s: float = Field(default=3.0, gt=0, le=30)
    db_statement_timeout_ms: int = Field(default=0, ge=0, le=120_000)
    # TLS mode for PostgreSQL connections: "" (defer to URL sslmode or disable),
    # "disable" (isolated internal Docker network / loopback only), "verify-ca", "verify-full".
    db_ssl_mode: Literal["", "disable", "require", "verify-ca", "verify-full"] = ""
    db_ssl_ca_file: str | None = None

    # Redis is only used in distributed mode (event_bus="redis").
    event_bus: Literal["local", "redis"] = "local"
    redis_url: str | None = None

    # NoDecode lets the validator accept a plain comma-separated list instead of JSON.
    cors_allowed_origins: Annotated[list[str], NoDecode] = []

    # --- authentication ---------------------------------------------------------------------
    # HS256 signing key. Required in production. In development and tests a random per-process
    # key is generated when this is unset (tokens then stop working after a restart).
    jwt_secret: SecretStr | None = None
    jwt_issuer: str = "krikbuzz"
    jwt_audience: str = "krikbuzz-web"
    access_token_ttl_minutes: int = Field(default=24 * 60, ge=1, le=7 * 24 * 60)

    # Argon2id cost. Defaults are the OWASP minimum profile (19 MiB, 2 passes, 1 lane); raise
    # them if the host can afford it. Hashing runs on a small bounded thread pool.
    argon2_memory_cost_kib: int = Field(default=19456, ge=8192, le=1_048_576)
    argon2_time_cost: int = Field(default=2, ge=1, le=10)
    argon2_parallelism: int = Field(default=1, ge=1, le=8)
    password_workers: int = Field(default=2, ge=1, le=16)
    password_max_waiting: int = Field(default=16, ge=0, le=256)  # beyond this, answer 503

    # Failed-login and signup limits (fixed windows kept in PostgreSQL).
    login_window_s: int = Field(default=900, ge=1)
    login_max_per_email_and_ip: int = Field(default=10, ge=1)
    login_max_per_email: int = Field(default=30, ge=1)
    login_max_per_ip: int = Field(default=60, ge=1)
    signup_window_s: int = Field(default=3600, ge=1)
    signup_max_per_ip: int = Field(default=30, ge=1)

    # Proxies whose X-Forwarded-For header may be believed (IP addresses or CIDR ranges).
    trusted_proxies: Annotated[list[str], NoDecode] = []
    max_body_bytes: int = Field(default=16 * 1024, ge=1024)
    chat_max_body_bytes: int = Field(default=4 * 1024, ge=512, le=16 * 1024)
    chat_rate_limit: int = Field(default=5, ge=1, le=60)
    chat_rate_window_s: float = Field(default=10.0, gt=0.1, le=300.0)

    # --- AI / LLM provider (moderation, commentary, Ask, summaries) -------------------------
    # Default "disabled" fails closed for chat moderation (HTTP 503) when unconfigured.
    # Explicit provider selection: never silently falls back from Azure to a third party.
    ai_provider: Literal["disabled", "openai_compatible", "azure_openai"] = "disabled"
    ai_model: str = ""
    ai_api_key: SecretStr | None = None
    ai_base_url: str = "https://api.openai.com/v1"
    ai_timeout_s: float = Field(default=4.0, gt=0.1, le=30.0)
    ai_connect_timeout_s: float = Field(default=2.0, gt=0.1, le=15.0)
    ai_max_concurrency: int = Field(default=8, ge=1, le=64)
    ai_circuit_failure_threshold: int = Field(default=5, ge=1, le=50)
    ai_circuit_cooldown_s: float = Field(default=30.0, ge=1.0, le=600.0)

    # Azure OpenAI settings (v1 Chat Completions endpoint by default; no legacy api-version needed).
    azure_openai_endpoint: str = ""
    azure_openai_api_key: SecretStr | None = None
    azure_openai_auth_mode: Literal["api_key", "managed_identity"] = "api_key"
    azure_openai_deployment: str = ""
    azure_openai_api_version: str = ""
    azure_openai_token_scope: str = "https://ai.azure.com/.default"  # noqa: S105
    azure_managed_identity_client_id: str = ""
    azure_openai_max_tokens_param: Literal["auto", "max_tokens", "max_completion_tokens"] = "auto"
    azure_openai_supports_temperature: bool | None = None
    azure_openai_response_format: Literal["json_schema", "json_object"] = "json_schema"
    azure_openai_reasoning_effort: Literal["", "minimal", "low", "medium", "high"] = ""

    # Feature flags & per-feature overrides (blank string inherits shared setting above).
    ai_moderation_enabled: bool = True
    ai_moderation_provider: Literal["", "disabled", "openai_compatible", "azure_openai"] = ""
    ai_moderation_model: str = ""
    ai_moderation_deployment: str = ""
    ai_moderation_api_key: SecretStr | None = None
    ai_moderation_base_url: str = ""
    ai_moderation_max_tokens: int = Field(default=64, ge=16, le=512)
    ai_moderation_max_concurrency: int = Field(default=4, ge=1, le=32)

    ai_commentary_enabled: bool = True
    ai_commentary_mode: Literal["all", "priority"] = "priority"
    ai_commentary_model: str = ""
    ai_commentary_deployment: str = ""
    ai_commentary_max_tokens: int = Field(default=120, ge=32, le=512)
    ai_commentary_max_concurrency: int = Field(default=2, ge=1, le=16)
    ai_commentary_batch_size: int = Field(default=4, ge=1, le=12)
    ai_commentary_max_wait_s: float = Field(default=9.0, gt=0.1, le=60.0)
    ai_commentary_min_spacing_s: float = Field(default=0.0, ge=0.0, le=60.0)
    ai_commentary_max_permanent_failures: int = Field(default=5, ge=1, le=5)
    ai_commentary_daily_budget: int = Field(default=0, ge=0)  # 0 = unlimited requests
    ai_commentary_recovery_rpm: int = Field(default=10, ge=1, le=600)

    ai_ask_enabled: bool = True
    ai_ask_model: str = ""
    ai_ask_deployment: str = ""
    ai_ask_max_tokens: int = Field(default=256, ge=32, le=1024)
    ai_ask_max_concurrency: int = Field(default=4, ge=1, le=32)
    ai_ask_phrase_enabled: bool = False
    ask_rate_limit: int = Field(default=10, ge=1, le=120)
    ask_rate_window_s: int = Field(default=60, ge=1, le=600)

    ai_summary_enabled: bool = True
    ai_summary_model: str = ""
    ai_summary_deployment: str = ""
    ai_summary_max_tokens: int = Field(default=256, ge=64, le=1024)
    ai_summary_max_concurrency: int = Field(default=1, ge=1, le=8)
    ai_summary_timeout_s: float = Field(default=8.0, ge=1.0, le=30.0)
    ai_summary_daily_budget: int = Field(default=0, ge=0, le=10_000)
    ai_summary_policy: Literal["disabled", "match_only", "innings_and_match"] = "innings_and_match"

    # Standards-based Web Push (disabled by default until VAPID keys are configured).
    push_enabled: bool = False
    vapid_public_key: str = ""
    vapid_private_key: SecretStr | None = None
    vapid_subject: str = ""

    # Durable AI cost controls (Decimal arithmetic; USD defaults are planning targets only).
    ai_budget_enabled: bool = True
    ai_total_budget_usd: Decimal = Field(default=Decimal("10.00"), ge=0)
    ai_daily_budget_usd: Decimal = Field(default=Decimal("0.25"), ge=0)
    ai_emergency_reserve_usd: Decimal = Field(default=Decimal("1.00"), ge=0)
    # Optional daily protection for interactive features (`moderation`, `ask`).
    # Defaults to 0 for backwards compatibility; e.g. set 0.20 / 0.80 with daily=1.00.
    ai_daily_interactive_reserve_usd: Decimal = Field(default=Decimal("0"), ge=0)
    ai_daily_background_budget_usd: Decimal = Field(default=Decimal("0"), ge=0)
    ai_daily_request_limit: int = Field(default=0, ge=0)  # 0 = unlimited
    ai_daily_input_token_limit: int = Field(default=0, ge=0)
    ai_daily_output_token_limit: int = Field(default=0, ge=0)
    ai_moderation_daily_request_limit: int = Field(default=0, ge=0)
    ai_ask_daily_request_limit: int = Field(default=0, ge=0)
    # Prices per 1M tokens (leave at 0 until updated from verified Azure deployment pricing).
    ai_price_input_per_mtok: Decimal = Field(default=Decimal("0"), ge=0)
    ai_price_cached_input_per_mtok: Decimal = Field(default=Decimal("0"), ge=0)
    ai_price_output_per_mtok: Decimal = Field(default=Decimal("0"), ge=0)
    ai_price_reasoning_per_mtok: Decimal = Field(default=Decimal("0"), ge=0)
    # --- live match ---------------------------------------------------------------------------
    live_enabled: bool = True  # initialise the demo stream and serve live data
    simulator_enabled: bool = True  # this instance may compete for the automatic simulator lease
    simulator_interval_ms: int = Field(default=2800, ge=500, le=2900)  # for a brand-new stream
    simulator_seed: int = 2026  # root seed of a brand-new stream; fixed once the stream exists
    lease_ttl_s: float = Field(default=10.0, gt=0.2, le=120)
    lease_renew_s: float = Field(default=2.0, gt=0.05, le=60)
    # Every instance polls PostgreSQL this often for deliveries it was not notified about.
    tail_poll_ms: int = Field(default=300, ge=250, le=500)
    ws_heartbeat_s: float = Field(default=5.0, gt=0.05, le=60)
    ws_queue_size: int = Field(default=200, ge=2, le=5000)  # outbound frames per client
    ws_pending_max: int = Field(default=1000, ge=2, le=50_000)  # live frames held during replay
    ws_ring_size: int = Field(default=2048, ge=16, le=50_000)  # recent frames kept in memory
    ws_send_timeout_s: float = Field(default=5.0, gt=0.01, le=60)
    ws_max_inbound_bytes: int = Field(default=1024, ge=16)
    replay_chunk: int = Field(default=500, ge=1, le=5000)
    replay_concurrency: int = Field(default=4, ge=1, le=64)  # database-backed replays at once
    history_concurrency: int = Field(default=2, ge=1, le=64)  # deep /balls reads at once

    # Readiness results are cached briefly so a public endpoint cannot hammer the database.
    ready_cache_s: float = Field(default=2.0, ge=0, le=30)
    ready_timeout_s: float = Field(default=2.0, gt=0, le=30)

    @field_validator("cors_allowed_origins", "trusted_proxies", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("cors_allowed_origins")
    @classmethod
    def _reject_wildcard_origin(cls, value: list[str]) -> list[str]:
        if "*" in value:
            raise ValueError("CORS_ALLOWED_ORIGINS must list explicit origins, not '*'")
        return value

    @field_validator("trusted_proxies")
    @classmethod
    def _check_proxy_networks(cls, value: list[str]) -> list[str]:
        for entry in value:
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError as exc:
                raise ValueError("TRUSTED_PROXIES must list IP addresses or CIDR ranges") from exc
        return value

    @field_validator(
        "jwt_secret",
        "ai_api_key",
        "ai_moderation_api_key",
        "azure_openai_api_key",
        "vapid_private_key",
        mode="before",
    )
    @classmethod
    def _blank_secret_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("migration_database_url", "db_ssl_ca_file", mode="before")
    @classmethod
    def _blank_optional_str_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("db_ssl_mode", mode="before")
    @classmethod
    def _normalize_ssl_mode(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("jwt_secret")
    @classmethod
    def _require_strong_secret(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value().encode()) < 32:
            raise ValueError("JWT_SECRET must be at least 32 bytes")
        if value is not None and len(set(value.get_secret_value())) < 10:
            raise ValueError("JWT_SECRET is too repetitive; generate one with generate-secret")
        return value

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _require_asyncpg_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            url = make_url(value)
        except Exception as exc:  # the message never echoes the URL, which may hold a password
            raise ValueError("DATABASE_URL is not a valid database URL") from exc
        if url.drivername != "postgresql+asyncpg":
            raise ValueError("DATABASE_URL must use the 'postgresql+asyncpg' driver")
        return value

    @model_validator(mode="after")
    def _check_database_tls(self) -> Self:
        # Validate TLS combination early at startup without echoing credentials.
        from krikbuzz.infra.db.connect import prepare_asyncpg_connection

        prepare_asyncpg_connection(
            self.database_url,
            ssl_mode=self.db_ssl_mode,
            ssl_ca_file=self.db_ssl_ca_file,
            connect_timeout_s=self.db_connect_timeout_s,
            statement_timeout_ms=self.db_statement_timeout_ms,
            is_production=self.is_production,
        )
        if self.migration_database_url is not None:
            prepare_asyncpg_connection(
                self.migration_database_url,
                ssl_mode=self.db_ssl_mode,
                ssl_ca_file=self.db_ssl_ca_file,
                connect_timeout_s=self.db_connect_timeout_s,
                is_production=self.is_production,
                for_migrations=True,
            )
        return self

    @model_validator(mode="after")
    def _check_production_auth(self) -> Self:
        if self.is_production and self.jwt_secret is None:
            raise ValueError("JWT_SECRET is required when APP_ENV=production")
        return self

    @model_validator(mode="after")
    def _check_redis(self) -> Self:
        if self.event_bus == "redis":
            if not self.redis_url:
                raise ValueError("REDIS_URL is required when EVENT_BUS=redis")
            if not self.redis_url.startswith(("redis://", "rediss://")):
                raise ValueError("REDIS_URL must start with redis:// or rediss://")
        return self

    @model_validator(mode="after")
    def _check_ai_base_url(self) -> Self:
        if self.ai_provider == "openai_compatible" and not self.ai_base_url.startswith(
            ("https://", "http://")
        ):
            raise ValueError("AI_BASE_URL must start with https:// or http://")
        if (
            self.ai_provider == "azure_openai"
            and self.azure_openai_endpoint
            and not self.azure_openai_endpoint.startswith(("https://", "http://"))
        ):
            raise ValueError("AZURE_OPENAI_ENDPOINT must start with https:// or http://")
        if self.ai_moderation_base_url and not self.ai_moderation_base_url.startswith(
            ("https://", "http://")
        ):
            raise ValueError("AI_MODERATION_BASE_URL must start with https:// or http://")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    """Process-wide settings, created on first use."""
    return Settings()
