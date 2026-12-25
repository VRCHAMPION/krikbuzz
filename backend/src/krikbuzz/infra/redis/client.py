"""Optional Redis client, created only when distributed mode is enabled."""

import asyncio
import logging

from redis.asyncio import Redis

log = logging.getLogger(__name__)


def create_redis(url: str, *, max_connections: int = 16) -> Redis:
    """Create a bounded client. Connections open lazily, so startup never needs Redis to be up."""
    return Redis.from_url(
        url,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
        socket_keepalive=True,
        health_check_interval=30,
        max_connections=max_connections,
    )


async def check_redis(client: Redis, timeout_s: float) -> bool:
    """Ping Redis. Never raises; failures are logged without details."""
    try:
        async with asyncio.timeout(timeout_s):
            await client.ping()
    except Exception as exc:
        log.warning("redis_check_failed", extra={"error_type": type(exc).__name__})
        return False
    return True
