"""Signup and login.

Security properties worth knowing when reading this file:

* A wrong password and an unknown email give the same 401 and cost the same time.
* Failed logins are limited per email+client, per email and per client. Every attempt is
  counted before the password is checked and refunded on success, so concurrent guesses
  cannot slip past the limit.
* New accounts are always fans. Roles are never read from request data.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.auth.passwords import PasswordService
from krikbuzz.app.auth.tokens import TokenService
from krikbuzz.app.ratelimit import RateLimiter
from krikbuzz.config import Settings
from krikbuzz.errors import AppError
from krikbuzz.infra.db import users
from krikbuzz.infra.db.engine import session_scope
from krikbuzz.infra.db.models import User


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """What the rest of the app may know about the caller, read fresh from the database."""

    id: uuid.UUID
    email: str
    name: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @classmethod
    def from_row(cls, row: User) -> AuthenticatedUser:
        return cls(row.id, row.email, row.name, row.role)


@dataclass(frozen=True, slots=True)
class AuthResult:
    token: str
    expires_at: datetime
    user: AuthenticatedUser


def invalid_credentials() -> AppError:
    return AppError("Incorrect email or password", code="INVALID_CREDENTIALS", status_code=401)


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:32]


class AuthService:
    def __init__(
        self,
        *,
        sessions: async_sessionmaker[AsyncSession],
        passwords: PasswordService,
        tokens: TokenService,
        limiter: RateLimiter,
        settings: Settings,
    ) -> None:
        self._sessions = sessions
        self._passwords = passwords
        self._tokens = tokens
        self._limiter = limiter
        self._settings = settings

    def _result(self, user: User) -> AuthResult:
        issued = self._tokens.issue(user.id)
        return AuthResult(issued.token, issued.expires_at, AuthenticatedUser.from_row(user))

    async def signup(self, *, email: str, password: str, name: str, client_ip: str) -> AuthResult:
        s = self._settings
        await self._limiter.hit_all(
            [(f"signup:ip:{client_ip}", s.signup_max_per_ip)],
            window_s=s.signup_window_s,
            message="Too many sign-ups from this address; try again later",
        )
        password_hash = await self._passwords.hash(password)
        async with session_scope(self._sessions) as session:
            user = await users.create_user(
                session, email=email, name=name, password_hash=password_hash
            )
        if user is None:
            raise AppError(
                "An account with this email already exists", code="EMAIL_TAKEN", status_code=409
            )
        return self._result(user)

    async def login(self, *, email: str, password: str, client_ip: str) -> AuthResult:
        s = self._settings
        counters = [
            (f"login:email-ip:{_digest(email, client_ip)}", s.login_max_per_email_and_ip),
            (f"login:email:{_digest(email)}", s.login_max_per_email),
            (f"login:ip:{client_ip}", s.login_max_per_ip),
        ]
        await self._limiter.hit_all(
            counters,
            window_s=s.login_window_s,
            message="Too many sign-in attempts; try again later",
        )
        async with self._sessions() as session:
            user = await users.get_by_email(session, email)
        check = await self._passwords.verify(user.password_hash if user else None, password)
        if user is None or not check.valid:
            raise invalid_credentials()
        if not user.is_active:
            raise AppError("This account is disabled", code="ACCOUNT_DISABLED", status_code=403)
        if check.needs_rehash:  # cost parameters were raised since this hash was made
            upgraded = await self._passwords.hash(password)
            async with session_scope(self._sessions) as session:
                await users.set_password_hash(session, user.id, upgraded)
        await self._limiter.refund([key for key, _ in counters], window_s=s.login_window_s)
        return self._result(user)
