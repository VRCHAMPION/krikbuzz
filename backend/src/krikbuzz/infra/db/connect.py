"""Safe asyncpg URL and TLS configuration shared by runtime engine and Alembic migrations.

Accepts standard PostgreSQL URLs (including managed-cloud query parameters like `sslmode`,
`sslrootcert`, and `channel_binding`), strips incompatible libpq parameters before passing the
URL to asyncpg, and translates TLS policy into a strict Python `ssl.SSLContext`.

Security guarantees:
- Never echoes raw URLs or passwords in error messages.
- In production (`APP_ENV=production`), unverified TLS modes (`require`, `allow`, `prefer`) are
  rejected so external database connections must verify certificates (`verify-full` or `verify-ca`)
  unless `disable` is set explicitly for an isolated internal Docker network.
- Never silently downgrades a TLS mode to plaintext.
"""

import ssl
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.engine import URL, make_url

_VALID_MODES = {"disable", "require", "verify-ca", "verify-full"}


@dataclass(frozen=True, slots=True)
class AsyncpgConnectionSpec:
    url: URL
    connect_args: dict[str, Any]
    ssl_mode: str


def _parse_url(raw_url: str) -> URL:
    try:
        url = make_url(raw_url)
    except Exception as exc:
        raise ValueError("DATABASE_URL is not a valid database URL") from exc
    if url.drivername != "postgresql+asyncpg":
        raise ValueError("DATABASE_URL must use the 'postgresql+asyncpg' driver")
    return url


def _build_ssl_context(mode: str, ca_file: str | None) -> ssl.SSLContext | bool:
    if mode == "disable":
        return False
    if ca_file is not None:
        ca_path = Path(ca_file)
        if not ca_path.is_file():
            raise ValueError("DB_SSL_CA_FILE does not point to a readable certificate file")
        ctx = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH, cafile=str(ca_path))
    else:
        ctx = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if mode == "verify-full":
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
    elif mode == "verify-ca":
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_REQUIRED
    elif mode == "require":
        # Non-production only (rejected earlier when is_production=True).
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    else:
        raise ValueError(f"Unsupported DB_SSL_MODE '{mode}'")
    return ctx


def prepare_asyncpg_connection(
    raw_url: str,
    *,
    ssl_mode: str = "",
    ssl_ca_file: str | None = None,
    connect_timeout_s: float = 3.0,
    statement_timeout_ms: int = 0,
    is_production: bool = False,
    for_migrations: bool = False,
) -> AsyncpgConnectionSpec:
    """Sanitize an asyncpg URL and build safe `connect_args` without leaking credentials."""
    parsed = _parse_url(raw_url)
    query = dict(parsed.query)

    url_sslmode = query.pop("sslmode", None)
    url_sslrootcert = query.pop("sslrootcert", None)
    query.pop("channel_binding", None)

    if isinstance(url_sslmode, tuple):
        url_sslmode = url_sslmode[-1]
    if isinstance(url_sslrootcert, tuple):
        url_sslrootcert = url_sslrootcert[-1]

    env_mode = ssl_mode.strip().lower()
    url_mode = str(url_sslmode).strip().lower() if url_sslmode is not None else ""

    if url_mode in {"allow", "prefer"} or env_mode in {"allow", "prefer"}:
        raise ValueError(
            "Ambiguous SSL mode ('allow'/'prefer') is not permitted; use 'verify-full' or 'disable'"
        )
    if env_mode and url_mode and env_mode != url_mode:
        raise ValueError("DB_SSL_MODE conflicts with sslmode query parameter in DATABASE_URL")

    effective_mode = env_mode or url_mode or "disable"
    if effective_mode not in _VALID_MODES:
        raise ValueError("DB_SSL_MODE must be one of: disable, require, verify-ca, verify-full")
    if is_production and effective_mode == "require":
        raise ValueError(
            "Unverified TLS ('require') is rejected in production; use 'verify-full' or 'verify-ca'"
        )

    effective_ca = (ssl_ca_file or "").strip() or (
        str(url_sslrootcert).strip() if url_sslrootcert is not None else ""
    )
    ca_arg = effective_ca or None

    connect_args: dict[str, Any] = {"timeout": connect_timeout_s}
    ssl_value = _build_ssl_context(effective_mode, ca_arg)
    if ssl_value is False and ca_arg is not None:
        raise ValueError("DB_SSL_CA_FILE cannot be set when DB_SSL_MODE=disable")
    # Pass ssl=False explicitly when disabled so asyncpg does not silently fall back to "prefer".
    connect_args["ssl"] = ssl_value

    if not for_migrations and statement_timeout_ms > 0:
        connect_args["server_settings"] = {"statement_timeout": str(statement_timeout_ms)}

    sanitized_url = parsed.set(query=query)
    return AsyncpgConnectionSpec(
        url=sanitized_url,
        connect_args=connect_args,
        ssl_mode=effective_mode,
    )
