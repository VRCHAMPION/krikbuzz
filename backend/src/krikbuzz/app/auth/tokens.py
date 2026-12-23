"""JWT access tokens (HS256).

A token only proves *who* the caller is. What they may do is always read from the user's
database row, so role changes and disabled accounts take effect immediately.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

ALGORITHM = "HS256"  # the only algorithm ever accepted
REQUIRED_CLAIMS = ["sub", "iss", "aud", "iat", "exp"]


class TokenError(Exception):
    """The token cannot be used. ``expired`` lets clients prompt for a fresh sign-in."""

    def __init__(self, *, expired: bool = False) -> None:
        super().__init__("token expired" if expired else "token invalid")
        self.expired = expired


@dataclass(frozen=True, slots=True)
class IssuedToken:
    token: str
    expires_at: datetime


class TokenService:
    def __init__(self, *, secret: str, issuer: str, audience: str, ttl: timedelta) -> None:
        self._secret = secret
        self._issuer = issuer
        self._audience = audience
        self._ttl = ttl

    def issue(self, user_id: uuid.UUID, *, now: datetime | None = None) -> IssuedToken:
        issued = (now or datetime.now(UTC)).replace(microsecond=0)
        expires = issued + self._ttl
        claims = {
            "sub": str(user_id),
            "iss": self._issuer,
            "aud": self._audience,
            "iat": issued,
            "exp": expires,
        }
        return IssuedToken(jwt.encode(claims, self._secret, algorithm=ALGORITHM), expires)

    def verify(self, token: str) -> uuid.UUID:
        """Return the user id in a valid token; raise TokenError otherwise."""
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],
                audience=self._audience,
                issuer=self._issuer,
                options={"require": REQUIRED_CLAIMS},
            )
        except jwt.ExpiredSignatureError as exc:
            raise TokenError(expired=True) from exc
        except jwt.PyJWTError as exc:
            raise TokenError from exc
        try:
            return uuid.UUID(str(claims["sub"]))
        except ValueError as exc:
            raise TokenError from exc
