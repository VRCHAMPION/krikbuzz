"""FastAPI dependencies. Shared resources live on `app.state` and are created in the lifespan.

Authorization always uses the user's current database row: a token proves identity only, so
a role change or a disabled account takes effect on the very next request.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.api.client_ip import client_ip
from krikbuzz.app.auth.service import AuthenticatedUser, AuthService
from krikbuzz.app.auth.tokens import TokenError, TokenService
from krikbuzz.app.readiness import ReadinessProbe
from krikbuzz.errors import AppError
from krikbuzz.infra.db import users
from krikbuzz.infra.db.models import ROLES

_bearer = HTTPBearer(auto_error=False, description="Access token from /api/auth/login")


def get_readiness_probe(request: Request) -> ReadinessProbe:
    probe: ReadinessProbe = request.app.state.readiness
    return probe


def get_auth_service(request: Request) -> AuthService:
    service: AuthService = request.app.state.auth
    return service


def get_token_service(request: Request) -> TokenService:
    tokens: TokenService = request.app.state.tokens
    return tokens


def get_client_ip(request: Request) -> str:
    return client_ip(request, request.app.state.trusted_networks)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """A session closed at the end of the request. Writers open transactions explicitly."""
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        yield session


def _unauthorized(code: str, detail: str, error: str | None = None) -> AppError:
    challenge = "Bearer" if error is None else f'Bearer error="{error}"'
    return AppError(detail, code=code, status_code=401, headers={"WWW-Authenticate": challenge})


async def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    tokens: Annotated[TokenService, Depends(get_token_service)],
) -> AuthenticatedUser:
    """The authenticated caller, or 401. Unknown and disabled accounts look like bad tokens.

    Acquires and immediately releases its own short session so downstream handlers (rate
    limiting, transactions) never deadlock by holding two pooled connections at once.
    """
    if credentials is None:
        raise _unauthorized("AUTHENTICATION_REQUIRED", "Authentication required")
    try:
        user_id = tokens.verify(credentials.credentials)
    except TokenError as exc:
        if exc.expired:
            raise _unauthorized("TOKEN_EXPIRED", "Token has expired", "invalid_token") from exc
        raise _unauthorized("TOKEN_INVALID", "Token is invalid", "invalid_token") from exc
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        row = await users.get_by_id(session, user_id)
    if row is None:
        raise _unauthorized("TOKEN_INVALID", "Token is invalid", "invalid_token")
    if not row.is_active:
        raise _unauthorized("ACCOUNT_DISABLED", "This account is disabled", "invalid_token")
    return AuthenticatedUser.from_row(row)


async def get_optional_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    tokens: Annotated[TokenService, Depends(get_token_service)],
) -> AuthenticatedUser | None:
    """For public endpoints: return the authenticated user, or None when absent/invalid.

    Per AUTH-004.5, an invalid or expired token on a public endpoint degrades to anonymous.
    """
    if credentials is None:
        return None
    try:
        user_id = tokens.verify(credentials.credentials)
    except TokenError:
        return None
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        row = await users.get_by_id(session, user_id)
    if row is None or not row.is_active:
        return None
    return AuthenticatedUser.from_row(row)


async def require_fan_or_admin(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> AuthenticatedUser:
    if user.role not in ROLES:
        raise AppError("Insufficient permissions", code="FORBIDDEN", status_code=403)
    return user


async def require_admin(
    user: Annotated[AuthenticatedUser, Depends(require_fan_or_admin)],
) -> AuthenticatedUser:
    if not user.is_admin:
        raise AppError("Administrator access required", code="FORBIDDEN", status_code=403)
    return user
