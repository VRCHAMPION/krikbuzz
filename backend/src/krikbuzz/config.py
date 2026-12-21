"""Environment-based application settings, validated at startup."""

from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator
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
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    db_connect_timeout_s: float = Field(default=3.0, gt=0, le=30)

    # Redis is only used in distributed mode (event_bus="redis").
    event_bus: Literal["local", "redis"] = "local"
    redis_url: str | None = None

    # NoDecode lets the validator accept a plain comma-separated list instead of JSON.
    cors_allowed_origins: Annotated[list[str], NoDecode] = []

    # Readiness results are cached briefly so a public endpoint cannot hammer the database.
    ready_cache_s: float = Field(default=2.0, ge=0, le=30)
    ready_timeout_s: float = Field(default=2.0, gt=0, le=30)

    @field_validator("cors_allowed_origins", mode="before")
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

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg_url(cls, value: str) -> str:
        try:
            url = make_url(value)
        except Exception as exc:  # the message never echoes the URL, which may hold a password
            raise ValueError("DATABASE_URL is not a valid database URL") from exc
        if url.drivername != "postgresql+asyncpg":
            raise ValueError("DATABASE_URL must use the 'postgresql+asyncpg' driver")
        return value

    @model_validator(mode="after")
    def _check_redis(self) -> Self:
        if self.event_bus == "redis":
            if not self.redis_url:
                raise ValueError("REDIS_URL is required when EVENT_BUS=redis")
            if not self.redis_url.startswith(("redis://", "rediss://")):
                raise ValueError("REDIS_URL must start with redis:// or rediss://")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    """Process-wide settings, created on first use."""
    return Settings()
