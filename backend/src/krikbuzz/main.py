"""Application factory and lifespan.

Run with: uvicorn --factory krikbuzz.main:create_app
"""

import logging
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from krikbuzz.api import ws
from krikbuzz.api.client_ip import parse_networks
from krikbuzz.api.errors import register_error_handlers
from krikbuzz.api.http import (
    ask,
    auth,
    chat,
    commentary,
    health,
    intelligence,
    live,
    predictions,
    push,
)
from krikbuzz.api.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from krikbuzz.app.ai import AIBudgetGuard, BudgetPolicy
from krikbuzz.app.ask import AskService
from krikbuzz.app.auth.passwords import PasswordService
from krikbuzz.app.auth.service import AuthService
from krikbuzz.app.auth.tokens import TokenService
from krikbuzz.app.chat.moderation import ModerationService
from krikbuzz.app.chat.service import ChatService
from krikbuzz.app.commentary import CommentaryWorker
from krikbuzz.app.intelligence import (
    IntelligenceService,
    SummaryWorker,
    enqueue_summary_on_delivery,
)
from krikbuzz.app.live.bus import RedisBus
from krikbuzz.app.live.runtime import LiveRuntime, new_instance_id
from krikbuzz.app.observability.logging import configure_logging
from krikbuzz.app.predictions.service import (
    PredictionService,
    settle_on_delivery,
    void_on_abandon,
)
from krikbuzz.app.push import PushService, PushWorker, enqueue_push_on_delivery
from krikbuzz.app.ratelimit import RateLimiter
from krikbuzz.app.readiness import ReadinessProbe
from krikbuzz.config import Settings, get_settings
from krikbuzz.infra.db.engine import create_engine, create_session_factory
from krikbuzz.infra.llm.registry import LLMRouter, build_llm_router
from krikbuzz.infra.redis.client import create_redis

log = logging.getLogger(__name__)
_CHAT_PATH_RE = re.compile(r"^/api/matches/[^/]+/chat/?$")
_ASK_PATH_RE = re.compile(r"^/api/matches/[^/]+/ask/?$")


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
    session_factory = create_session_factory(engine)
    passwords = PasswordService(
        memory_cost_kib=settings.argon2_memory_cost_kib,
        time_cost=settings.argon2_time_cost,
        parallelism=settings.argon2_parallelism,
        workers=settings.password_workers,
        max_waiting=settings.password_max_waiting,
    )
    app.state.engine = engine
    app.state.session_factory = session_factory
    limiter = RateLimiter(session_factory)
    app.state.limiter = limiter
    app.state.predictions = PredictionService(session_factory, limiter)
    # Reuse a pre-injected router/moderation service if a test supplied one via app.state.
    ai_budget = AIBudgetGuard(session_factory, BudgetPolicy.from_settings(settings))
    app.state.ai_budget = ai_budget
    llm_router: LLMRouter | None = getattr(app.state, "llm_router", None)
    owns_router = llm_router is None
    if llm_router is None:
        llm_router = build_llm_router(settings)
        llm_router.set_budget_guard(ai_budget)
        app.state.llm_router = llm_router
    moderation: ModerationService | None = getattr(app.state, "moderation", None)
    if moderation is None:
        moderation = ModerationService(
            llm_router.provider_for("moderation"),
            router=llm_router,
            timeout_s=settings.ai_timeout_s,
            max_tokens=settings.ai_moderation_max_tokens,
        )
        app.state.moderation = moderation
    app.state.chat = ChatService(
        session_factory,
        moderation,
        window_s=settings.chat_rate_window_s,
        max_per_window=settings.chat_rate_limit,
    )
    app.state.ask = AskService(
        session_factory,
        limiter,
        llm_router,
        rate_limit=settings.ask_rate_limit,
        rate_window_s=settings.ask_rate_window_s,
        timeout_s=max(2.0, settings.ai_timeout_s),
        max_tokens=settings.ai_ask_max_tokens,
        phrase_enabled=settings.ai_ask_phrase_enabled,
    )
    app.state.auth = AuthService(
        sessions=session_factory,
        passwords=passwords,
        tokens=app.state.tokens,
        limiter=limiter,
        settings=settings,
    )
    app.state.redis = redis
    app.state.readiness = probe
    commentary_worker = CommentaryWorker(
        session_factory,
        llm_router,
        batch_size=settings.ai_commentary_batch_size,
        max_wait_s=settings.ai_commentary_max_wait_s,
        max_tokens_per_item=settings.ai_commentary_max_tokens,
        min_spacing_s=settings.ai_commentary_min_spacing_s,
        max_permanent_failures=settings.ai_commentary_max_permanent_failures,
        daily_budget=settings.ai_commentary_daily_budget,
        recovery_rpm=settings.ai_commentary_recovery_rpm,
        timeout_s=max(2.0, settings.ai_timeout_s),
        mode=settings.ai_commentary_mode,
        budget_guard=ai_budget if owns_router else None,
    )
    app.state.commentary_worker = commentary_worker
    app.state.intelligence = IntelligenceService(session_factory)
    summary_worker = SummaryWorker(
        session_factory,
        llm_router,
        policy=settings.ai_summary_policy,
        max_tokens=settings.ai_summary_max_tokens,
        timeout_s=settings.ai_summary_timeout_s,
    )
    app.state.summary_worker = summary_worker
    vapid_priv = (
        settings.vapid_private_key.get_secret_value()
        if settings.vapid_private_key is not None
        else ""
    )
    push_service = PushService(
        session_factory,
        enabled=settings.push_enabled,
        vapid_public_key=settings.vapid_public_key,
        vapid_private_key=vapid_priv,
        vapid_subject=settings.vapid_subject,
    )
    app.state.push = push_service
    push_worker = PushWorker(
        session_factory,
        enabled=push_service.enabled,
        vapid_private_key=vapid_priv,
        vapid_subject=settings.vapid_subject,
    )
    app.state.push_worker = push_worker
    runtime: LiveRuntime | None = None
    if settings.live_enabled:
        instance_id = new_instance_id()
        runtime = LiveRuntime(
            session_factory,
            settings,
            bus=RedisBus(redis, instance_id) if redis is not None else None,
            instance_id=instance_id,
        )
        commentary_worker.set_publisher(runtime.publish_outbox_frames)
        summary_worker.set_publisher(runtime.publish_outbox_frames)
        runtime.service.delivery_hooks.append(settle_on_delivery)
        runtime.service.delivery_hooks.append(enqueue_summary_on_delivery)
        runtime.service.delivery_hooks.append(enqueue_push_on_delivery)
        runtime.service.abandon_hooks.append(void_on_abandon)
        runtime.maintenance_hooks.append(app.state.predictions.reconcile_pending)
        runtime.maintenance_hooks.append(app.state.chat.cleanup_expired)
        runtime.maintenance_hooks.append(push_worker.cleanup_expired)
        runtime.on_ball_published.append(commentary_worker.wake)
        runtime.on_ball_published.append(summary_worker.wake)
        runtime.on_ball_published.append(push_worker.wake)
        runtime.leader_tasks.append(commentary_worker.run)
        runtime.leader_tasks.append(summary_worker.run)
        runtime.leader_tasks.append(push_worker.run)
        runtime.start()
    app.state.live = runtime
    log.info("startup", extra={"env": settings.app_env, "event_bus": settings.event_bus})
    try:
        yield
    finally:
        probe.draining = True  # readiness turns 503 first so proxies stop routing here
        if runtime is not None:
            await runtime.stop()  # release the simulator lease, close sockets with 1012
        if owns_router and llm_router is not None:
            await llm_router.aclose()
        if redis is not None:
            await redis.aclose()
        passwords.close()
        await engine.dispose()
        log.info("shutdown")


def _token_service(settings: Settings) -> TokenService:
    if settings.jwt_secret is not None:
        secret = settings.jwt_secret.get_secret_value()
    else:  # development and tests only: production refuses to start without a key
        secret = secrets.token_urlsafe(48)
        log.warning("JWT_SECRET is not set: using a random key; tokens will not survive a restart")
    return TokenService(
        secret=secret,
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        ttl=timedelta(minutes=settings.access_token_ttl_minutes),
    )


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
    app.state.trusted_networks = parse_networks(settings.trusted_proxies)
    app.state.tokens = _token_service(settings)

    register_error_handlers(app)
    if settings.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allowed_origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-Push-Device-Token"],
            expose_headers=["X-Request-ID", "Retry-After"],
        )
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=4)
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_body_bytes,
        path_limits=(
            (_CHAT_PATH_RE, settings.chat_max_body_bytes),
            (_ASK_PATH_RE, 4 * 1024),
        ),
    )
    # Added last so it is outermost: it sees every response, including CORS and error ones.
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(live.router)
    app.include_router(predictions.router)
    app.include_router(commentary.router)
    app.include_router(chat.router)
    app.include_router(ask.router)
    app.include_router(intelligence.router)
    app.include_router(push.router)
    app.include_router(ws.router)
    return app
