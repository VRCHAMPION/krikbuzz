"""Readiness: are the dependencies this instance needs reachable right now?"""

import time

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from krikbuzz.infra.db.health import check_database
from krikbuzz.infra.redis.client import check_redis


class ReadinessProbe:
    """Checks PostgreSQL, plus Redis in distributed mode, and caches the result briefly."""

    def __init__(
        self,
        engine: AsyncEngine,
        redis: Redis | None,
        *,
        timeout_s: float,
        cache_s: float,
    ) -> None:
        self._engine = engine
        self._redis = redis
        self._timeout_s = timeout_s
        self._cache_s = cache_s
        self._cached: tuple[float, bool] | None = None
        # Set when shutdown begins so load balancers stop sending new traffic.
        self.draining = False

    async def is_ready(self) -> bool:
        if self.draining:
            return False
        now = time.monotonic()
        if self._cached is not None and now - self._cached[0] < self._cache_s:
            return self._cached[1]
        ready = await check_database(self._engine, self._timeout_s)
        if ready and self._redis is not None:
            ready = await check_redis(self._redis, self._timeout_s)
        self._cached = (now, ready)
        return ready
