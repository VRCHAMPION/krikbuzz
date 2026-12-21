"""Database liveness probe used by readiness."""

import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

log = logging.getLogger(__name__)


async def check_database(engine: AsyncEngine, timeout_s: float) -> bool:
    """Run `SELECT 1` on a real connection. Never raises; failures are logged without details."""
    try:
        async with asyncio.timeout(timeout_s), engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        log.warning("database_check_failed", extra={"error_type": type(exc).__name__})
        return False
    return True
