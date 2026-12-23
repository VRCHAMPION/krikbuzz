"""Prediction endpoint: POST /api/matches/{id}/predictions (organizer contract)."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from starlette.responses import JSONResponse

from krikbuzz.api.deps import require_fan_or_admin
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
