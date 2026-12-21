"""Liveness and readiness endpoints.

`/api/health` is an organizer contract: exactly `{"status":"ok"}` and no dependency checks.
`/api/ready` is for the reverse proxy and reports only a boolean, never infrastructure details.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from starlette.responses import JSONResponse

from krikbuzz.api.deps import get_readiness_probe
from krikbuzz.app.readiness import ReadinessProbe

router = APIRouter(prefix="/api", tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    ready: bool


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/ready", response_model=ReadyResponse, responses={503: {"model": ReadyResponse}})
async def ready(
    probe: Annotated[ReadinessProbe, Depends(get_readiness_probe)],
) -> JSONResponse:
    is_ready = await probe.is_ready()
    return JSONResponse({"ready": is_ready}, status_code=200 if is_ready else 503)
