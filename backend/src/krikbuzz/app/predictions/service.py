"""Transaction-safe prediction submission and cycle-abandon void hook."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.payload import iso
from krikbuzz.app.live.service import AbandonContext
from krikbuzz.app.ratelimit import RateLimiter
from krikbuzz.domain.predictions import is_over_open
from krikbuzz.errors import AppError
from krikbuzz.infra.db import live
from krikbuzz.infra.db import predictions as predictions_db
from krikbuzz.infra.db.predictions import PredictionRow

PREDICTION_RATE_LIMIT = 30
PREDICTION_RATE_WINDOW_S = 60


class PredictionExistsError(AppError):
    status_code = 409
    code = "PREDICTION_EXISTS"

    def __init__(self, prediction: dict[str, Any]) -> None:
        super().__init__(
            f"You have already predicted over {prediction['over']} of innings "
            f"{prediction['innings']}.",
            code="PREDICTION_EXISTS",
            status_code=409,
        )
        self.prediction = prediction


def serialize_prediction(row: PredictionRow, match_id: str) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": row.id,
        "matchId": match_id,
        "cycle": row.cycle_no,
        "innings": row.innings,
        "over": row.over_no,
        "bucket": row.bucket,
        "status": row.status,
        "createdAt": iso(row.created_at),
    }
    if row.status == "settled":
        data.update(
            {
                "truncated": row.truncated,
                "actualRuns": row.actual_runs,
                "actualBucket": row.actual_bucket,
                "points": row.points,
                "settledAt": iso(row.settled_at) if row.settled_at else None,
            }
        )
    elif row.status == "void":
        data.update(
            {
                "voidReason": row.void_reason,
                "settledAt": iso(row.settled_at) if row.settled_at else None,
            }
        )
    return data


async def void_on_abandon(context: AbandonContext) -> None:
    """Abandon hook: void every pending prediction of the abandoned cycle atomically."""
    await predictions_db.void_pending_for_cycle(
        context.tx, cycle_id=context.cycle_id, reason="cycle_abandoned"
    )


class PredictionService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        limiter: RateLimiter,
    ) -> None:
        self._sessions = sessions
        self._limiter = limiter

    async def submit(
        self,
        *,
        match_id: str,
        user_id: uuid.UUID,
        innings: int,
        over_no: int,
        bucket: str,
        expected_cycle: int | None = None,
    ) -> dict[str, Any]:
        """Submit a prediction under a shared stream lock (`FOR SHARE`).

        Because `tick()` and `new_match()` take `FOR UPDATE` on the same `match_streams` row,
        a prediction and the first delivery of its over are strictly serialized: either the
        prediction commits first (and is eligible for settlement), or it sees the updated
        gate and is rejected with 409 `PREDICTION_CLOSED`.
        """
        if match_id != live.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)

        await self._limiter.hit_all(
            [(f"prediction:{user_id}", PREDICTION_RATE_LIMIT)],
            window_s=PREDICTION_RATE_WINDOW_S,
            message="Too many prediction attempts; please wait a moment",
        )

        async with self._sessions() as session, session.begin():
            await live.set_local_timeouts(session)
            stream = await live.lock_stream_shared(session)
            if stream.cycle_id is None:
                raise AppError(
                    "The live match is starting; try again shortly",
                    code="SERVICE_UNAVAILABLE",
                    status_code=503,
                    headers={"Retry-After": "2"},
                )
            cycle = await live.get_cycle(session, stream.cycle_id)
            if expected_cycle is not None and cycle.cycle_no != expected_cycle:
                raise AppError(
                    f"Match cycle {expected_cycle} is no longer active.",
                    code="PREDICTION_CLOSED",
                    status_code=409,
                )
            if not is_over_open(
                gate_innings=stream.innings,
                gate_next_over=stream.next_over_no,
                target_innings=innings,
                target_over=over_no,
            ):
                raise AppError(
                    f"Predictions for innings {innings}, over {over_no} are closed.",
                    code="PREDICTION_CLOSED",
                    status_code=409,
                )
            inserted = await predictions_db.insert_prediction(
                session,
                user_id=user_id,
                cycle_id=stream.cycle_id,
                cycle_no=cycle.cycle_no,
                innings=innings,
                over_no=over_no,
                bucket=bucket,
            )
            if inserted is None:
                existing = await predictions_db.get_prediction_for_user_over(
                    session,
                    user_id=user_id,
                    cycle_id=stream.cycle_id,
                    innings=innings,
                    over_no=over_no,
                )
                assert existing is not None
                raise PredictionExistsError(serialize_prediction(existing, stream.public_id))
            return serialize_prediction(inserted, stream.public_id)
