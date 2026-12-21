"""FastAPI dependencies. Shared resources live on `app.state` and are created in the lifespan."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.readiness import ReadinessProbe


def get_readiness_probe(request: Request) -> ReadinessProbe:
    probe: ReadinessProbe = request.app.state.readiness
    return probe


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """A session closed at the end of the request. Writers open transactions explicitly."""
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        yield session
