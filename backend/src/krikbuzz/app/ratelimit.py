"""Fixed-window rate limiting shared by every instance, using PostgreSQL time.

Each hit is one atomic upsert, so concurrent requests and several app instances all see the
same counter. No Redis is needed. Limitation: a fixed window allows a burst of up to twice the
limit across a window boundary; that is acceptable for abuse protection (not for billing).
"""

import math
import secrets
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.errors import AppError
from krikbuzz.infra.db.engine import session_scope

_WINDOW_START = (
    "date_bin(make_interval(secs => CAST(:w AS double precision)), clock_timestamp(), "
    "TIMESTAMPTZ '2000-01-01 00:00:00+00')"
)
_HIT = text(
    f"""
    INSERT INTO rate_counters (key, window_start, count)
    VALUES (:key, {_WINDOW_START}, 1)
    ON CONFLICT (key, window_start) DO UPDATE SET count = rate_counters.count + 1
    RETURNING count,
      EXTRACT(EPOCH FROM (window_start + make_interval(secs => CAST(:w AS double precision))
                          - clock_timestamp())) AS retry_after
    """
)
_REFUND = text(
    f"""
    UPDATE rate_counters SET count = GREATEST(count - 1, 0)
    WHERE key = :key AND window_start = {_WINDOW_START}
    """
)
_PURGE = text("DELETE FROM rate_counters WHERE window_start < now() - interval '1 day'")


class RateLimiter:
    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = factory

    async def hit_all(
        self, limits: Sequence[tuple[str, int]], *, window_s: int, message: str
    ) -> None:
        """Count one attempt against every key; raise 429 if any key is over its limit.

        All counters are incremented even when one is over, so a flood keeps being limited.
        """
        retry_after = 0
        async with session_scope(self._factory) as session:
            for key, limit in limits:
                hits, seconds_left = (
                    await session.execute(_HIT, {"key": key, "w": float(window_s)})
                ).one()
                if hits > limit:
                    retry_after = max(retry_after, math.ceil(seconds_left))
                if hits == 1 and secrets.randbelow(25) == 0:
                    await session.execute(_PURGE)  # housekeeping, rarely and cheaply
        if retry_after:
            raise AppError(
                message,
                code="RATE_LIMITED",
                status_code=429,
                headers={"Retry-After": str(max(retry_after, 1))},
            )

    async def refund(self, keys: Sequence[str], *, window_s: int) -> None:
        """Give back one attempt (used so successful logins do not count as failures)."""
        async with session_scope(self._factory) as session:
            for key in keys:
                await session.execute(_REFUND, {"key": key, "w": float(window_s)})
