"""HTTP endpoints for G2 innings summaries, completed summaries, highlights, and catch-up."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from starlette.responses import JSONResponse

from krikbuzz.app.intelligence import IntelligenceService, parse_language
from krikbuzz.app.ratelimit import RateLimiter
from krikbuzz.errors import AppError

router = APIRouter(prefix="/api", tags=["intelligence"])


def get_intelligence(request: Request) -> IntelligenceService:
    svc: IntelligenceService | None = getattr(request.app.state, "intelligence", None)
    if svc is None:
        raise AppError(
            "Match intelligence is starting; try again shortly",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
        )
    return svc


IntelDep = Annotated[IntelligenceService, Depends(get_intelligence)]


async def _rate_limit(request: Request, bucket: str, max_hits: int = 60) -> None:
    limiter: RateLimiter | None = getattr(request.app.state, "limiter", None)
    if limiter is None:
        return
    host = request.client.host if request.client else "anon"
    await limiter.hit_all(
        [(f"intel:{bucket}:{host}", max_hits)],
        window_s=60,
        message="Too many summary requests. Please wait a moment.",
    )


@router.get("/matches/{match_id}/innings/{innings}/summary")
async def innings_summary(
    request: Request,
    match_id: str,
    innings: int,
    svc: IntelDep,
    cycle: Annotated[int | None, Query(ge=1)] = None,
    lang: str | None = None,
) -> JSONResponse:
    await _rate_limit(request, "inn_sum", 60)
    data = await svc.get_innings_summary(
        match_id=match_id, innings=innings, cycle_no=cycle, lang=parse_language(lang)
    )
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/matches/{match_id}/summary")
async def match_summary(
    request: Request,
    match_id: str,
    svc: IntelDep,
    cycle: Annotated[int | None, Query(ge=1)] = None,
    lang: str | None = None,
) -> JSONResponse:
    await _rate_limit(request, "sum", 60)
    data = await svc.get_match_summary(match_id=match_id, cycle_no=cycle, lang=parse_language(lang))
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/matches/{match_id}/summaries/recent")
async def recent_summaries(
    request: Request,
    match_id: str,
    svc: IntelDep,
    limit: Annotated[int, Query(ge=1, le=30)] = 10,
) -> JSONResponse:
    await _rate_limit(request, "recent", 60)
    data = await svc.get_recent_summaries(match_id=match_id, limit=limit)
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/matches/{match_id}/highlights")
async def match_highlights(
    request: Request,
    match_id: str,
    svc: IntelDep,
    cycle: Annotated[int | None, Query(ge=1)] = None,
    innings: Annotated[int | None, Query(ge=1, le=2)] = None,
    kind: str | None = None,
    limit: Annotated[int, Query(ge=1, le=40)] = 30,
) -> JSONResponse:
    await _rate_limit(request, "hl", 60)
    if kind is not None and kind not in {
        "all",
        "wicket",
        "boundary",
        "milestone",
        "partnership",
        "over",
        "result",
    }:
        raise AppError("Invalid highlight kind", code="VALIDATION_ERROR", status_code=400)
    data = await svc.get_highlights(
        match_id=match_id, cycle_no=cycle, innings=innings, kind=kind, limit=limit
    )
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/matches/{match_id}/catch-up")
async def match_catch_up(
    request: Request,
    match_id: str,
    svc: IntelDep,
    since_seq: Annotated[int | None, Query(alias="sinceSeq", ge=0)] = None,
    since_cycle: Annotated[int | None, Query(alias="sinceCycle", ge=1)] = None,
    overs: Annotated[int | None, Query(ge=1, le=20)] = None,
    balls: Annotated[int | None, Query(ge=1, le=120)] = None,
    innings: Annotated[bool, Query(alias="currentInnings")] = False,
    lang: str | None = None,
) -> JSONResponse:
    await _rate_limit(request, "catchup", 60)
    data = await svc.get_catch_up(
        match_id=match_id,
        since_seq=since_seq,
        since_cycle=since_cycle,
        overs=overs,
        balls=balls,
        innings_only=innings,
        lang=parse_language(lang),
    )
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/matches/{match_id}/intelligence")
async def match_intelligence(
    request: Request,
    match_id: str,
    svc: IntelDep,
    cycle: Annotated[int | None, Query(ge=1)] = None,
    lang: str | None = None,
) -> JSONResponse:
    await _rate_limit(request, "intel", 60)
    data = await svc.get_intelligence(match_id=match_id, cycle_no=cycle, lang=parse_language(lang))
    return JSONResponse(data, headers={"Cache-Control": "no-store"})
