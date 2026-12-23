"""SQL for prediction persistence and cycle-abandon voiding.

Submission runs inside the caller's transaction while holding `FOR SHARE` on `match_streams`,
so it serializes cleanly against `tick` and `new_match` (which hold `FOR UPDATE`).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from krikbuzz.infra.db.live import STREAM_ID

_PREDICTION_COLUMNS = """
    p.id, c.cycle_no, p.innings, p.over_no, p.bucket, p.status, p.truncated,
    p.actual_runs, p.actual_bucket, p.points, p.void_reason, p.created_at, p.settled_at
"""


@dataclass(frozen=True, slots=True)
class PredictionRow:
    id: int
    cycle_no: int
    innings: int
    over_no: int
    bucket: str
    status: str
    truncated: bool
    actual_runs: int | None
    actual_bucket: str | None
    points: int | None
    void_reason: str | None
    created_at: datetime
    settled_at: datetime | None


def _row(row: Any, *, cycle_no: int | None = None) -> PredictionRow:
    return PredictionRow(
        id=int(row.id),
        cycle_no=int(row.cycle_no) if cycle_no is None else cycle_no,
        innings=int(row.innings),
        over_no=int(row.over_no),
        bucket=str(row.bucket),
        status=str(row.status),
        truncated=bool(row.truncated),
        actual_runs=None if row.actual_runs is None else int(row.actual_runs),
        actual_bucket=None if row.actual_bucket is None else str(row.actual_bucket),
        points=None if row.points is None else int(row.points),
        void_reason=None if row.void_reason is None else str(row.void_reason),
        created_at=row.created_at,
        settled_at=row.settled_at,
    )


async def insert_prediction(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    cycle_id: int,
    cycle_no: int,
    innings: int,
    over_no: int,
    bucket: str,
) -> PredictionRow | None:
    """Insert a pending prediction, or return None on unique (user, cycle, innings, over) clash."""
    row = (
        await session.execute(
            text(
                """
                INSERT INTO predictions (stream_id, user_id, cycle_id, innings, over_no, bucket)
                VALUES (:stream, :user_id, :cycle_id, :innings, :over_no, :bucket)
                ON CONFLICT (user_id, cycle_id, innings, over_no) DO NOTHING
                RETURNING id, innings, over_no, bucket, status, truncated,
                  actual_runs, actual_bucket, points, void_reason, created_at, settled_at
                """
            ),
            {
                "stream": STREAM_ID,
                "user_id": user_id,
                "cycle_id": cycle_id,
                "innings": innings,
                "over_no": over_no,
                "bucket": bucket,
            },
        )
    ).first()
    return _row(row, cycle_no=cycle_no) if row is not None else None


async def get_prediction_for_user_over(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    cycle_id: int,
    innings: int,
    over_no: int,
) -> PredictionRow | None:
    row = (
        await session.execute(
            text(
                f"""
                SELECT {_PREDICTION_COLUMNS}
                FROM predictions p
                JOIN match_cycles c ON c.id = p.cycle_id
                WHERE p.user_id = :user_id AND p.cycle_id = :cycle_id
                  AND p.innings = :innings AND p.over_no = :over_no
                """  # noqa: S608
            ),
            {
                "user_id": user_id,
                "cycle_id": cycle_id,
                "innings": innings,
                "over_no": over_no,
            },
        )
    ).first()
    return _row(row) if row is not None else None


async def void_pending_for_cycle(
    session: AsyncSession, *, cycle_id: int, reason: str = "cycle_abandoned"
) -> int:
    """Void every pending prediction of a cycle inside the caller's transaction."""
    result = await session.execute(
        text(
            """
            UPDATE predictions
            SET status = 'void',
                void_reason = :reason,
                settled_at = clock_timestamp()
            WHERE cycle_id = :cycle_id AND status = 'pending'
            """
        ),
        {"cycle_id": cycle_id, "reason": reason},
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
