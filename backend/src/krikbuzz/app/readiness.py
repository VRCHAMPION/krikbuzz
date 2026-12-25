"""Readiness: are the dependencies this instance needs reachable right now?"""

import time

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from krikbuzz.infra.db.health import check_database
from krikbuzz.infra.redis.client import check_redis


class ReadinessProbe:
    """Checks authoritative PostgreSQL for routing readiness and reports Redis status separately.

    Keeping `/api/ready` anchored to PostgreSQL ensures Mode C reverse proxies continue serving
    reads, writes, and WebSockets via PostgreSQL reconciliation during a Redis outage (SCALE-002.4),
    while admin diagnostics expose Redis degradation honestly.
    """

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
        self._redis_cached: tuple[float, bool] | None = None
        # Set when shutdown begins so load balancers stop sending new traffic.
        self.draining = False

    async def is_ready(self) -> bool:
        if self.draining:
            return False
        now = time.monotonic()
        if self._cached is not None and now - self._cached[0] < self._cache_s:
            return self._cached[1]
        ready = await check_database(self._engine, self._timeout_s)
        self._cached = (now, ready)
        return ready

    async def redis_status(self) -> bool | None:
        """Return Redis reachability (`None` when Redis bus is disabled); cached briefly."""
        if self._redis is None:
            return None
        now = time.monotonic()
        if self._redis_cached is not None and now - self._redis_cached[0] < max(self._cache_s, 1.0):
            return self._redis_cached[1]
        ok = await check_redis(self._redis, self._timeout_s)
        self._redis_cached = (now, ok)
        return ok
