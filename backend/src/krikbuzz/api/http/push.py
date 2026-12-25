"""HTTP endpoints for Web Push configuration, subscriptions, and preferences."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import JSONResponse, Response

from krikbuzz.api.deps import get_optional_user
from krikbuzz.app.auth.service import AuthenticatedUser
from krikbuzz.app.push import PushService
from krikbuzz.app.ratelimit import RateLimiter
from krikbuzz.errors import AppError

router = APIRouter(prefix="/api/push", tags=["push"])


def get_push_service(request: Request) -> PushService:
    svc: PushService | None = getattr(request.app.state, "push", None)
    if svc is None:
        raise AppError(
            "Push service is unavailable",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
        )
    return svc


PushDep = Annotated[PushService, Depends(get_push_service)]
OptUserDep = Annotated[AuthenticatedUser | None, Depends(get_optional_user)]


class _Keys(BaseModel):
    model_config = ConfigDict(extra="forbid")
    p256dh: str = Field(min_length=16, max_length=256)
    auth: str = Field(min_length=8, max_length=256)


class _Prefs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wickets: bool = True
    milestones: bool = False
    inningsEnd: bool = False
    matchResult: bool = True
    newMatch: bool = False
    quietMode: bool = False
    currentMatchOnly: bool = True


class SubscribeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    matchId: str = Field(default="demo", min_length=1, max_length=64)
    endpoint: str = Field(min_length=16, max_length=2048)
    keys: _Keys
    prefs: _Prefs | None = None


class PrefsUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prefs: _Prefs


async def _rate_limit(request: Request, bucket: str, max_hits: int) -> None:
    limiter: RateLimiter | None = getattr(request.app.state, "limiter", None)
    if limiter is None:
        return
    host = request.client.host if request.client else "anon"
    await limiter.hit_all(
        [(f"push:{bucket}:{host}", max_hits)],
        window_s=60,
        message="Too many notification requests. Please wait a moment.",
    )


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise AppError("Subscription not found", code="NOT_FOUND", status_code=404) from exc


@router.get("/config")
async def push_config(svc: PushDep) -> JSONResponse:
    return JSONResponse(svc.config_payload(), headers={"Cache-Control": "no-store"})


@router.post("/subscriptions", status_code=201)
async def create_subscription(
    request: Request,
    body: SubscribeBody,
    svc: PushDep,
    user: OptUserDep,
) -> JSONResponse:
    await _rate_limit(request, "sub", 20)
    prefs_dict: dict[str, Any] | None = body.prefs.model_dump() if body.prefs is not None else None
    result = await svc.subscribe(
        match_id=body.matchId,
        endpoint=body.endpoint,
        p256dh=body.keys.p256dh,
        auth=body.keys.auth,
        prefs=prefs_dict,
        user_id=user.id if user is not None else None,
    )
    return JSONResponse(result, status_code=201, headers={"Cache-Control": "no-store"})


@router.patch("/subscriptions/{subscription_id}")
async def update_subscription(
    request: Request,
    subscription_id: str,
    body: PrefsUpdateBody,
    svc: PushDep,
    user: OptUserDep,
    device_token: Annotated[str | None, Header(alias="X-Push-Device-Token")] = None,
) -> JSONResponse:
    await _rate_limit(request, "upd", 30)
    result = await svc.update_prefs(
        sub_id=_parse_uuid(subscription_id),
        prefs=body.prefs.model_dump(),
        user_id=user.id if user is not None else None,
        device_token=device_token,
    )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.delete("/subscriptions/{subscription_id}", status_code=204)
async def delete_subscription(
    request: Request,
    subscription_id: str,
    svc: PushDep,
    user: OptUserDep,
    device_token: Annotated[str | None, Header(alias="X-Push-Device-Token")] = None,
) -> Response:
    await _rate_limit(request, "del", 30)
    await svc.unsubscribe(
        sub_id=_parse_uuid(subscription_id),
        user_id=user.id if user is not None else None,
        device_token=device_token,
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
