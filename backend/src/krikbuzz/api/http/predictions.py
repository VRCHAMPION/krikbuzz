"""Prediction and leaderboard endpoints (organizer contract + personal history)."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from starlette.responses import JSONResponse

from krikbuzz.api.deps import get_optional_user, require_fan_or_admin
from krikbuzz.app.auth.service import AuthenticatedUser
from krikbuzz.app.predictions.service import PredictionExistsError, PredictionService
from krikbuzz.domain.predictions import Bucket

router = APIRouter(prefix="/api", tags=["predictions"])


def get_prediction_service(request: Request) -> PredictionService:
    service: PredictionService = request.app.state.predictions
    return service


class SubmitPredictionRequest(BaseModel):
    # Unknown fields (userId, role, status, points, createdAt, ...) are ignored.
    model_config = ConfigDict(extra="ignore")

    innings: StrictInt
    over: StrictInt = Field(ge=1, le=20)
    bucket: Bucket
    cycle: StrictInt | None = Field(default=None, ge=1)  # optional first-party guard

    @field_validator("innings")
    @classmethod
    def _valid_innings(cls, value: int) -> Literal[1, 2]:
        if value == 1:
            return 1
        if value == 2:
            return 2
        raise ValueError("innings must be 1 or 2")


@router.post("/matches/{match_id}/predictions", status_code=201)
async def submit_prediction(
    match_id: str,
    body: SubmitPredictionRequest,
    user: Annotated[AuthenticatedUser, Depends(require_fan_or_admin)],
    service: Annotated[PredictionService, Depends(get_prediction_service)],
) -> JSONResponse:
    try:
        prediction = await service.submit(
            match_id=match_id,
            user_id=user.id,
            innings=body.innings,
            over_no=body.over,
            bucket=body.bucket,
            expected_cycle=body.cycle,
        )
    except PredictionExistsError as exc:
        return JSONResponse(
            {"detail": exc.detail, "code": exc.code, "prediction": exc.prediction},
            status_code=exc.status_code,
        )
    return JSONResponse({"prediction": prediction}, status_code=201)


@router.get("/matches/{match_id}/leaderboard")
async def get_leaderboard(
    match_id: str,
    service: Annotated[PredictionService, Depends(get_prediction_service)],
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    scope: str = Query(default="all"),
    limit: int = Query(default=50, ge=1, le=100),
) -> JSONResponse:
    """Public leaderboard (`scope=all` lifetime or `scope=cycle` current match cycle)."""
    data = await service.leaderboard(
        match_id=match_id,
        scope=scope,
        limit=limit,
        viewer_id=user.id if user is not None else None,
    )
    headers = (
        {"Cache-Control": "private, no-store", "Vary": "Authorization"}
        if user is not None
        else {"Cache-Control": "no-store", "Vary": "Authorization"}
    )
    return JSONResponse(data, headers=headers)


@router.get("/matches/{match_id}/predictions/me")
async def get_my_predictions(
    match_id: str,
    user: Annotated[AuthenticatedUser, Depends(require_fan_or_admin)],
    service: Annotated[PredictionService, Depends(get_prediction_service)],
    scope: str = Query(default="recent"),
    cycle: int | None = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
) -> JSONResponse:
    """Authenticated user's own prediction history and lifetime statistics."""
    data = await service.my_history(
        match_id=match_id,
        user_id=user.id,
        scope=scope,
        cycle_no=cycle,
        limit=limit,
    )
    return JSONResponse(data, headers={"Cache-Control": "no-store"})
