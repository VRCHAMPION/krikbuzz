"""Application factory and lifespan.

Run with: uvicorn --factory krikbuzz.main:create_app
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from krikbuzz.api.errors import register_error_handlers
from krikbuzz.api.http import health
from krikbuzz.api.middleware import RequestContextMiddleware
from krikbuzz.app.observability.logging import configure_logging
from krikbuzz.app.readiness import ReadinessProbe
from krikbuzz.config import Settings, get_settings
from krikbuzz.infra.db.engine import create_engine, create_session_factory
from krikbuzz.infra.redis.client import create_redis

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    engine = create_engine(settings)  # lazy: the database may still be starting
    redis = (
        create_redis(settings.redis_url)
        if settings.event_bus == "redis" and settings.redis_url
        else None
    )
    probe = ReadinessProbe(
        engine, redis, timeout_s=settings.ready_timeout_s, cache_s=settings.ready_cache_s
    )
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.redis = redis
    app.state.readiness = probe
    log.info("startup", extra={"env": settings.app_env, "event_bus": settings.event_bus})
    try:
        yield
    finally:
        probe.draining = True  # readiness turns 503 first so proxies stop routing here
        if redis is not None:
            await redis.aclose()
        await engine.dispose()
        log.info("shutdown")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    app = FastAPI(
        title="Krikbuzz Live",
        lifespan=lifespan,
        # Interactive docs live under /api so a reverse proxy only needs to route /api and /ws.
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/api/openapi.json",
    )
    app.state.settings = settings

    register_error_handlers(app)
    if settings.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allowed_origins,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID", "Retry-After"],
        )
    # Added last so it is outermost: it sees every response, including CORS and error ones.
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router)
    return app
