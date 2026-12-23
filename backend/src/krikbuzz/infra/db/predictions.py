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


async def void_unplayed_after_innings_end(
    session: AsyncSession, *, cycle_id: int, innings: int, after_over_no: int
) -> int:
    """Void pending predictions for overs of `innings` that never started."""
    result = await session.execute(
        text(
            """
            UPDATE predictions
            SET status = 'void',
                void_reason = 'innings_ended',
                settled_at = clock_timestamp()
            WHERE cycle_id = :cycle_id
              AND innings = :innings
              AND over_no > :after_over_no
              AND status = 'pending'
            """
        ),
        {"cycle_id": cycle_id, "innings": innings, "after_over_no": after_over_no},
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


@dataclass(frozen=True, slots=True)
class SettlementOutcome:
    settled_count: int
    actual_runs: int
    actual_bucket: str
    truncated: bool


async def settle_over(
    session: AsyncSession,
    *,
    cycle_id: int,
    innings: int,
    over_no: int,
    actual_runs: int,
    actual_bucket: str,
    truncated: bool,
) -> SettlementOutcome:
    """Atomically settle pending predictions for one over and upsert `leaderboard_totals`.

    Idempotent: only rows with `status = 'pending'` are transitioned and returned, so running
    this again (sequentially or concurrently) updates zero rows and adds zero points.
    """
    settled_count = await session.scalar(
        text(
            """
            WITH settled AS (
              UPDATE predictions p
                 SET status = 'settled',
                     actual_runs = :runs,
                     actual_bucket = :actual,
                     truncated = :truncated,
                     points = CASE
                       WHEN p.bucket = :actual THEN 10
                       WHEN p.bucket = '6-10' OR :actual = '6-10' THEN 3
                       ELSE 0
                     END,
                     settled_at = clock_timestamp()
               WHERE p.cycle_id = :cycle_id
                 AND p.innings = :innings
                 AND p.over_no = :over_no
                 AND p.status = 'pending'
              RETURNING p.user_id, p.points, (p.bucket = :actual) AS exact
            ),
            agg AS (
              SELECT user_id,
                     SUM(points)::integer AS points,
                     COUNT(*)::integer AS settled,
                     SUM(CASE WHEN exact THEN 1 ELSE 0 END)::integer AS exact
              FROM settled
              GROUP BY user_id
            ),
            upserted AS (
              INSERT INTO leaderboard_totals
                (stream_id, user_id, points, settled, exact, updated_at)
              SELECT :stream, user_id, points, settled, exact, clock_timestamp()
              FROM agg
              ON CONFLICT (stream_id, user_id) DO UPDATE
                 SET points = leaderboard_totals.points + EXCLUDED.points,
                     settled = leaderboard_totals.settled + EXCLUDED.settled,
                     exact = leaderboard_totals.exact + EXCLUDED.exact,
                     updated_at = clock_timestamp()
              RETURNING user_id
            )
            SELECT (SELECT COUNT(*)::integer FROM settled)
                 + (SELECT COUNT(*)::integer FROM upserted) * 0
            """
        ),
        {
            "stream": STREAM_ID,
            "cycle_id": cycle_id,
            "innings": innings,
            "over_no": over_no,
            "runs": actual_runs,
            "actual": actual_bucket,
            "truncated": truncated,
        },
    )
    return SettlementOutcome(
        settled_count=int(settled_count or 0),
        actual_runs=actual_runs,
        actual_bucket=actual_bucket,
        truncated=truncated,
    )


@dataclass(frozen=True, slots=True)
class OverdueGroup:
    cycle_id: int
    cycle_no: int
    innings: int
    over_no: int
    kind: str  # "settle" | "void_innings" | "void_abandoned"
    actual_runs: int | None
    truncated: bool
    ball_seq: int | None


async def find_overdue_pending_groups(
    session: AsyncSession, *, limit: int = 50
) -> list[OverdueGroup]:
    """Find bounded pending prediction groups whose over ended or cycle was abandoned."""
    rows = (
        await session.execute(
            text(
                """
                WITH pending_groups AS (
                  SELECT DISTINCT p.cycle_id, c.cycle_no, c.status AS cycle_status,
                         p.innings, p.over_no
                  FROM predictions p
                  JOIN match_cycles c ON c.id = p.cycle_id
                  WHERE p.status = 'pending'
                  LIMIT :limit
                ),
                over_stats AS (
                  SELECT g.cycle_id, g.cycle_no, g.cycle_status, g.innings, g.over_no,
                         SUM(b.total_runs)::integer AS runs,
                         COUNT(b.seq)::integer AS ball_count,
                         COALESCE(bool_or(b.legal_in_over = 6), false) AS complete_over,
                         COALESCE(bool_or(b.innings_end IS NOT NULL), false) AS ended_in_over,
                         MAX(b.seq)::bigint AS last_seq
                  FROM pending_groups g
                  LEFT JOIN balls b
                    ON b.stream_id = :stream
                   AND b.cycle_id = g.cycle_id
                   AND b.innings = g.innings
                   AND b.over_no = g.over_no
                  GROUP BY g.cycle_id, g.cycle_no, g.cycle_status, g.innings, g.over_no
                ),
                innings_end AS (
                  SELECT g.cycle_id, g.innings, MAX(b.over_no)::integer AS last_over
                  FROM pending_groups g
                  JOIN balls b
                    ON b.stream_id = :stream
                   AND b.cycle_id = g.cycle_id
                   AND b.innings = g.innings
                   AND b.innings_end IS NOT NULL
                  GROUP BY g.cycle_id, g.innings
                )
                SELECT s.cycle_id, s.cycle_no, s.innings, s.over_no,
                       s.cycle_status, s.runs, s.ball_count, s.complete_over,
                       s.ended_in_over, s.last_seq, e.last_over
                FROM over_stats s
                LEFT JOIN innings_end e
                  ON e.cycle_id = s.cycle_id AND e.innings = s.innings
                WHERE s.cycle_status = 'abandoned'
                   OR s.complete_over
                   OR s.ended_in_over
                   OR (e.last_over IS NOT NULL AND s.over_no > e.last_over)
                ORDER BY s.cycle_id, s.innings, s.over_no
                """
            ),
            {"stream": STREAM_ID, "limit": limit},
        )
    ).all()
    groups: list[OverdueGroup] = []
    for r in rows:
        if r.cycle_status == "abandoned" and not (r.complete_over or r.ended_in_over):
            groups.append(
                OverdueGroup(
                    int(r.cycle_id),
                    int(r.cycle_no),
                    int(r.innings),
                    int(r.over_no),
                    "void_abandoned",
                    None,
                    False,
                    None,
                )
            )
        elif r.complete_over or r.ended_in_over:
            groups.append(
                OverdueGroup(
                    int(r.cycle_id),
                    int(r.cycle_no),
                    int(r.innings),
                    int(r.over_no),
                    "settle",
                    int(r.runs or 0),
                    not bool(r.complete_over),
                    None if r.last_seq is None else int(r.last_seq),
                )
            )
        else:
            groups.append(
                OverdueGroup(
                    int(r.cycle_id),
                    int(r.cycle_no),
                    int(r.innings),
                    int(r.over_no),
                    "void_innings",
                    None,
                    False,
                    None,
                )
            )
    return groups


@dataclass(frozen=True, slots=True)
class LeaderboardRow:
    rank: int
    user_id: uuid.UUID
    name: str
    points: int
    settled: int
    exact: int


async def get_leaderboard_all(
    session: AsyncSession, *, limit: int, viewer_id: uuid.UUID | None
) -> tuple[list[LeaderboardRow], LeaderboardRow | None]:
    """Lifetime leaderboard across all cycles of `demo` (never exposes email/credentials)."""
    rows = (
        await session.execute(
            text(
                """
                WITH ranked AS (
                  SELECT RANK() OVER (ORDER BY t.points DESC)::integer AS rank,
                         t.user_id, u.name, t.points, t.settled, t.exact
                  FROM leaderboard_totals t
                  JOIN users u ON u.id = t.user_id
                  WHERE t.stream_id = :stream AND t.settled > 0
                )
                SELECT rank, user_id, name, points, settled, exact
                FROM ranked
                ORDER BY points DESC, exact DESC, name ASC, user_id ASC
                LIMIT :limit
                """
            ),
            {"stream": STREAM_ID, "limit": limit},
        )
    ).all()
    entries = [
        LeaderboardRow(
            int(r.rank), r.user_id, str(r.name), int(r.points), int(r.settled), int(r.exact)
        )
        for r in rows
    ]
    me: LeaderboardRow | None = None
    if viewer_id is not None:
        me = next((e for e in entries if e.user_id == viewer_id), None)
        if me is None:
            row = (
                await session.execute(
                    text(
                        """
                        WITH ranked AS (
                          SELECT RANK() OVER (ORDER BY t.points DESC)::integer AS rank,
                                 t.user_id, u.name, t.points, t.settled, t.exact
                          FROM leaderboard_totals t
                          JOIN users u ON u.id = t.user_id
                          WHERE t.stream_id = :stream AND t.settled > 0
                        )
                        SELECT rank, user_id, name, points, settled, exact
                        FROM ranked
                        WHERE user_id = CAST(:viewer_id AS uuid)
                        """
                    ),
                    {"stream": STREAM_ID, "viewer_id": viewer_id},
                )
            ).first()
            if row is not None:
                me = LeaderboardRow(
                    int(row.rank),
                    row.user_id,
                    str(row.name),
                    int(row.points),
                    int(row.settled),
                    int(row.exact),
                )
    return entries, me


async def get_leaderboard_cycle(
    session: AsyncSession, *, cycle_id: int, limit: int, viewer_id: uuid.UUID | None
) -> tuple[list[LeaderboardRow], LeaderboardRow | None]:
    """Current-cycle leaderboard derived from settled predictions (indexed partial scan)."""
    cte = """
        WITH totals AS (
          SELECT p.user_id,
                 SUM(p.points)::integer AS points,
                 COUNT(*)::integer AS settled,
                 SUM(CASE WHEN p.bucket = p.actual_bucket THEN 1 ELSE 0 END)::integer AS exact
          FROM predictions p
          WHERE p.stream_id = :stream
            AND p.cycle_id = :cycle_id
            AND p.status = 'settled'
          GROUP BY p.user_id
        ),
        ranked AS (
          SELECT RANK() OVER (ORDER BY t.points DESC)::integer AS rank,
                 t.user_id, u.name, t.points, t.settled, t.exact
          FROM totals t
          JOIN users u ON u.id = t.user_id
        )
    """
    rows = (
        await session.execute(
            text(
                f"{cte} SELECT rank, user_id, name, points, settled, exact "  # noqa: S608
                "FROM ranked ORDER BY points DESC, exact DESC, name ASC, user_id ASC LIMIT :limit"
            ),
            {"stream": STREAM_ID, "cycle_id": cycle_id, "limit": limit},
        )
    ).all()
    entries = [
        LeaderboardRow(
            int(r.rank), r.user_id, str(r.name), int(r.points), int(r.settled), int(r.exact)
        )
        for r in rows
    ]
    me: LeaderboardRow | None = None
    if viewer_id is not None:
        me = next((e for e in entries if e.user_id == viewer_id), None)
        if me is None:
            row = (
                await session.execute(
                    text(
                        f"{cte} SELECT rank, user_id, name, points, settled, exact "  # noqa: S608
                        "FROM ranked WHERE user_id = CAST(:viewer_id AS uuid)"
                    ),
                    {"stream": STREAM_ID, "cycle_id": cycle_id, "viewer_id": viewer_id},
                )
            ).first()
            if row is not None:
                me = LeaderboardRow(
                    int(row.rank),
                    row.user_id,
                    str(row.name),
                    int(row.points),
                    int(row.settled),
                    int(row.exact),
                )
    return entries, me


async def list_user_predictions(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    current_cycle_id: int,
    scope: str,
    cycle_no: int | None,
    limit: int,
) -> list[PredictionRow]:
    """Return bounded prediction history strictly for `user_id`."""
    where = ["p.stream_id = :stream", "p.user_id = CAST(:user_id AS uuid)"]
    params: dict[str, Any] = {"stream": STREAM_ID, "user_id": user_id, "limit": limit}

    if cycle_no is not None:
        where.append("c.cycle_no = :cycle_no")
        params["cycle_no"] = cycle_no
    elif scope == "current":
        where.append("p.cycle_id = :current_cycle_id")
        params["current_cycle_id"] = current_cycle_id
    elif scope == "recent":
        where.append(
            "(p.cycle_id = :current_cycle_id OR p.cycle_id = ("
            "  SELECT id FROM match_cycles WHERE stream_id = :stream "
            "  AND status IN ('completed', 'abandoned') AND id <> :current_cycle_id "
            "  ORDER BY cycle_no DESC LIMIT 1"
            "))"
        )
        params["current_cycle_id"] = current_cycle_id
    elif scope in ("pending", "settled", "void"):
        where.append("p.status = :status")
        params["status"] = scope
    # scope == "all": no extra filter

    sql = (
        f"SELECT {_PREDICTION_COLUMNS} "  # noqa: S608
        "FROM predictions p JOIN match_cycles c ON c.id = p.cycle_id "
        f"WHERE {' AND '.join(where)} "
        "ORDER BY c.cycle_no DESC, p.innings DESC, p.over_no DESC, p.id DESC "
        "LIMIT :limit"
    )
    rows = (await session.execute(text(sql), params)).all()
    return [_row(r) for r in rows]


async def get_user_chronological_outcomes(
    session: AsyncSession, *, user_id: uuid.UUID
) -> list[tuple[str, int | None]]:
    """All `(status, points)` for `user_id` ordered by cricket chronology for streak calculation."""
    rows = (
        await session.execute(
            text(
                """
                SELECT p.status, p.points
                FROM predictions p
                JOIN match_cycles c ON c.id = p.cycle_id
                WHERE p.stream_id = :stream AND p.user_id = CAST(:user_id AS uuid)
                ORDER BY c.cycle_no ASC, p.innings ASC, p.over_no ASC
                """
            ),
            {"stream": STREAM_ID, "user_id": user_id},
        )
    ).all()
    return [(str(r.status), None if r.points is None else int(r.points)) for r in rows]


async def get_user_summary_counts(session: AsyncSession, *, user_id: uuid.UUID) -> dict[str, int]:
    row = (
        await session.execute(
            text(
                """
                SELECT COUNT(*)::integer AS submitted,
                  COUNT(*) FILTER (WHERE status = 'pending')::integer AS pending,
                  COUNT(*) FILTER (WHERE status = 'settled')::integer AS settled,
                  COUNT(*) FILTER (WHERE status = 'void')::integer AS void,
                  COUNT(*) FILTER (WHERE status = 'settled' AND points = 10)::integer AS exact,
                  COUNT(*) FILTER (WHERE status = 'settled' AND points = 3)::integer AS adjacent,
                  COUNT(*) FILTER (WHERE status = 'settled' AND points = 0)::integer AS incorrect,
                  COALESCE(SUM(points) FILTER (WHERE status = 'settled'), 0)::integer AS points
                FROM predictions
                WHERE stream_id = :stream AND user_id = CAST(:user_id AS uuid)
                """
            ),
            {"stream": STREAM_ID, "user_id": user_id},
        )
    ).one()
    return {
        "submitted": int(row.submitted),
        "pending": int(row.pending),
        "settled": int(row.settled),
        "void": int(row.void),
        "exact": int(row.exact),
        "adjacent": int(row.adjacent),
        "incorrect": int(row.incorrect),
        "points": int(row.points),
    }


async def verify_leaderboard_totals(session: AsyncSession) -> list[dict[str, Any]]:
    """Compare `leaderboard_totals` against settled `predictions` without modifying anything."""
    rows = (
        await session.execute(
            text(
                """
                WITH expected AS (
                  SELECT user_id,
                         SUM(points)::integer AS points,
                         COUNT(*)::integer AS settled,
                         SUM(CASE WHEN bucket = actual_bucket THEN 1 ELSE 0 END)::integer AS exact
                  FROM predictions
                  WHERE stream_id = :stream AND status = 'settled'
                  GROUP BY user_id
                )
                SELECT COALESCE(e.user_id, t.user_id) AS user_id,
                       COALESCE(e.points, 0) AS expected_points,
                       COALESCE(t.points, 0) AS actual_points,
                       COALESCE(e.settled, 0) AS expected_settled,
                       COALESCE(t.settled, 0) AS actual_settled,
                       COALESCE(e.exact, 0) AS expected_exact,
                       COALESCE(t.exact, 0) AS actual_exact
                FROM expected e
                FULL OUTER JOIN leaderboard_totals t
                  ON t.stream_id = :stream AND t.user_id = e.user_id
                WHERE COALESCE(e.points, 0) <> COALESCE(t.points, 0)
                   OR COALESCE(e.settled, 0) <> COALESCE(t.settled, 0)
                   OR COALESCE(e.exact, 0) <> COALESCE(t.exact, 0)
                """
            ),
            {"stream": STREAM_ID},
        )
    ).all()
    return [
        {
            "userId": str(r.user_id),
            "expectedPoints": int(r.expected_points),
            "actualPoints": int(r.actual_points),
            "expectedSettled": int(r.expected_settled),
            "actualSettled": int(r.actual_settled),
            "expectedExact": int(r.expected_exact),
            "actualExact": int(r.actual_exact),
        }
        for r in rows
    ]
