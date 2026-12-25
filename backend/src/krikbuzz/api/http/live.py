"""Match endpoints: list, snapshot, delivery history, freshness, simulate, admin status."""

import re
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import JSONResponse, Response, StreamingResponse

from krikbuzz.api.deps import require_admin
from krikbuzz.app.auth.service import AuthenticatedUser
from krikbuzz.app.live.payload import compact, iso
from krikbuzz.app.live.runtime import LiveRuntime
from krikbuzz.app.live.service import StreamNotReady
from krikbuzz.app.ratelimit import RateLimiter
from krikbuzz.errors import AppError
from krikbuzz.infra.db import commentary as commentary_db
from krikbuzz.infra.db.live import PUBLIC_ID

router = APIRouter(prefix="/api", tags=["live"])

_NON_NEGATIVE_INT = re.compile(r"^[0-9]{1,18}$")
MAX_LIMIT = 100_000
STALE_AFTER_MS = 30_000


def get_live(request: Request) -> LiveRuntime:
    live: LiveRuntime | None = getattr(request.app.state, "live", None)
    if live is None or not live.ready:
        raise AppError(
            "The live match is starting; try again shortly",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
            headers={"Retry-After": "2"},
        )
    return live


LiveDep = Annotated[LiveRuntime, Depends(get_live)]


def _known_match(match_id: str) -> None:
    if match_id != PUBLIC_ID:
        raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)


def _json(raw: bytes, status_code: int = 200) -> Response:
    return Response(raw, status_code=status_code, media_type="application/json")


@router.get("/matches")
async def list_matches(live: LiveDep) -> Response:
    snap, _ = await live.snapshot()
    item = {
        "id": snap["matchId"],
        "simulated": snap["simulated"],
        "status": snap["status"],
        "cycle": snap["cycle"]["no"],
        "teams": snap["cycle"]["teams"],
        "latestSeq": snap["latestSeq"],
        "lastBallAt": snap["lastBallAt"],
        "score": {
            k: snap["scoreboard"][k] for k in ("innings", "runs", "wickets", "overs", "target")
        },
    }
    return _json(compact({"matches": [item]}).encode())


@router.get("/matches/{match_id}")
async def match_snapshot(match_id: str, live: LiveDep) -> Response:
    _known_match(match_id)
    _, raw = await live.snapshot()
    return _json(raw)


def _parse_since(raw: str | None) -> int:
    if raw is None or raw == "":
        return 0
    if not _NON_NEGATIVE_INT.match(raw):
        raise AppError(
            "since must be a non-negative integer", code="VALIDATION_ERROR", status_code=400
        )
    return int(raw)


def _parse_limit(raw: str | None) -> int | None:
    if raw is None:
        return None
    if not _NON_NEGATIVE_INT.match(raw) or not 1 <= int(raw) <= MAX_LIMIT:
        raise AppError(
            f"limit must be between 1 and {MAX_LIMIT}", code="VALIDATION_ERROR", status_code=400
        )
    return int(raw)


@router.get("/matches/{match_id}/balls")
async def match_balls(
    match_id: str, live: LiveDep, since: str | None = None, limit: str | None = None
) -> StreamingResponse:
    """Every delivery with seq > since, in order, as `{"balls":[...]}`, streamed in chunks.

    The upper bound is fixed when the request starts (a committed high-water mark), so the
    result is a consistent prefix of the log while memory use stays at one chunk."""
    _known_match(match_id)
    after = _parse_since(since)
    cap = _parse_limit(limit)
    store = live.hub.channels[PUBLIC_ID].store
    chunk = live.settings.replay_chunk
    high = await store.max_seq()
    upper = high if cap is None else min(high, after + cap)

    async def body() -> AsyncIterator[bytes]:
        deep = upper - after > chunk
        if deep:
            await live.history_slots.acquire()
        try:
            yield b'{"balls":['
            cursor, first = after, True
            while cursor < upper:
                rows = await store.fetch_after(cursor, upper, chunk)
                if not rows:
                    break
                text = ",".join(p for _, p in rows)
                yield (text if first else "," + text).encode()
                first, cursor = False, rows[-1][0]
            more = cap is not None and upper < high
            yield b'],"hasMore":true}' if more else b"]}"
        finally:
            if deep:
                live.history_slots.release()

    return StreamingResponse(body(), media_type="application/json")


class SimulateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action: Literal["step", "new_match", "set_interval"] = "step"
    interval_ms: int | None = Field(default=None, alias="intervalMs", ge=500, le=2900)


def _public_id(owner: str | None) -> str | None:
    return owner.rsplit(":", 1)[-1] if owner else None


async def _simulator_view(live: LiveRuntime) -> dict[str, Any]:
    status = await live.service.admin_status()
    return {
        "leader": _public_id(status["leader"]),
        "epoch": status["epoch"],
        "intervalMs": status["intervalMs"],
        "cycle": status["cycle"],
        "latestSeq": status["latestSeq"],
        "lastBallAt": iso(status["lastBallAt"]) if status["lastBallAt"] else None,
    }


@router.post("/matches/{match_id}/simulate")
async def simulate(
    request: Request,
    match_id: str,
    live: LiveDep,
    admin: Annotated[AuthenticatedUser, Depends(require_admin)],
    body: SimulateRequest | None = None,
) -> JSONResponse:
    """Administrator-only. Every delivery still comes from the cricket engine; no request can
    set a score, an outcome or a sequence number."""
    _known_match(match_id)
    limiter: RateLimiter = request.app.state.limiter
    await limiter.hit_all(
        [(f"simulate:{admin.id}", 2)], window_s=1, message="Too many simulator commands"
    )
    command = body or SimulateRequest()
    if command.action == "step":
        await live.manual_step(admin.id)
    elif command.action == "new_match":
        await live.new_match(admin.id)
    else:
        if command.interval_ms is None:
            raise AppError(
                "intervalMs is required for set_interval", code="VALIDATION_ERROR", status_code=400
            )
        await live.service.set_interval(command.interval_ms, actor=admin.id)
    return JSONResponse(
        {"status": "ok", "action": command.action, "simulator": await _simulator_view(live)}
    )


@router.get("/admin/status")
async def admin_status(
    request: Request, live: LiveDep, _: Annotated[AuthenticatedUser, Depends(require_admin)]
) -> JSONResponse:
    moderation = getattr(request.app.state, "moderation", None)
    llm_router = getattr(request.app.state, "llm_router", None)
    ai_budget = getattr(request.app.state, "ai_budget", None)
    ask_service = getattr(request.app.state, "ask", None)
    commentary_worker = getattr(request.app.state, "commentary_worker", None)
    body: dict[str, Any] = {"simulator": await _simulator_view(live), "instance": live.metrics()}
    probe = getattr(request.app.state, "readiness", None)
    if probe is not None and hasattr(probe, "redis_status"):
        r_ok = await probe.redis_status()
        body["redis"] = {
            "enabled": r_ok is not None,
            "reachable": r_ok,
            "degraded": r_ok is False,
        }
    engine = getattr(request.app.state, "engine", None)
    pool = getattr(engine, "pool", None) if engine is not None else None
    if pool is not None and hasattr(pool, "size") and hasattr(pool, "checkedout"):
        body["dbPool"] = {
            "size": int(pool.size()),
            "checkedOut": int(pool.checkedout()),
            "overflow": int(pool.overflow()) if hasattr(pool, "overflow") else 0,
        }
    if moderation is not None:
        body["moderation"] = {
            "configured": moderation.configured,
            **moderation.recent_failures(),
        }
    if llm_router is not None:
        body["ai"] = llm_router.status_snapshot()
    if ai_budget is not None:
        try:
            body["aiBudget"] = await ai_budget.status_snapshot()
        except Exception as exc:
            body["aiBudget"] = {"error": type(exc).__name__}
    if ask_service is not None and hasattr(ask_service, "metrics"):
        body["ask"] = ask_service.metrics()
    if commentary_worker is not None:
        async with request.app.state.session_factory() as session:
            db_stats = await commentary_db.commentary_stats(session)
        body["commentary"] = {**db_stats, **commentary_worker.metrics()}
    summary_worker = getattr(request.app.state, "summary_worker", None)
    if summary_worker is not None and hasattr(summary_worker, "metrics"):
        body["summary"] = summary_worker.metrics()
    push_worker = getattr(request.app.state, "push_worker", None)
    if push_worker is not None and hasattr(push_worker, "metrics"):
        body["push"] = push_worker.metrics()
    return JSONResponse(body)


@router.get("/freshness")
async def freshness(request: Request) -> JSONResponse:
    live: LiveRuntime | None = getattr(request.app.state, "live", None)
    if live is None:
        raise AppError("Live data is disabled", code="SERVICE_UNAVAILABLE", status_code=503)
    try:
        data = await live.service.freshness()
    except StreamNotReady:
        return JSONResponse({"detail": "Match not started", "code": "NOT_READY"}, status_code=503)
    last: datetime | None = data["lastBallAt"]
    age = data["ageMs"]
    body = {
        "latestSeq": data["latestSeq"],
        "lastBallAt": iso(last) if last else None,
        "serverTime": iso(data["serverTime"]),
        "ageMs": age,
    }
    stale = age is None or age > STALE_AFTER_MS
    return JSONResponse(
        body, status_code=503 if stale else 200, headers={"Cache-Control": "no-store"}
    )
