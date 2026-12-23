from collections.abc import AsyncIterator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.auth.helpers import Running, running_app


@pytest_asyncio.fixture
async def running(schema_engine: AsyncEngine, schema_database: str) -> AsyncIterator[Running]:
    async with running_app(schema_database) as app:
        yield app
