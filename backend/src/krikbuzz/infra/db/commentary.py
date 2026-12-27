"""SQL repository for durable commentary jobs, fenced claims, hydration, and admin metrics."""

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from krikbuzz.infra.db import live

CLAIM_EXPIRE_S = 30.0
LIVE_LANE_WINDOW_S = 60.0


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    seq: int
    cycle_id: int
    cycle_no: int
    attempts: int
    permanent_failures: int
    prev_status: str
    claim_token: uuid.UUID
    payload: dict[str, Any]


async def count_due_jobs(session: AsyncSession, *, live_only: bool = False) -> int:
    if live_only:
        val = await session.scalar(
            text(
                """
                SELECT COUNT(*)
                FROM ball_commentary bc
                JOIN balls b ON b.stream_id = bc.stream_id AND b.seq = bc.seq
                WHERE bc.stream_id = :sid
                  AND (
                    (bc.status IN ('pending', 'delayed') AND bc.next_attempt_at
                     <= clock_timestamp())
                    OR (bc.status = 'in_progress'
                        AND bc.claimed_at < clock_timestamp() - make_interval(secs => :expire_s))
                  )
                  AND b.created_at >= clock_timestamp() - make_interval(secs => :live_s)
                """
            ),
            {"sid": live.STREAM_ID, "expire_s": CLAIM_EXPIRE_S, "live_s": LIVE_LANE_WINDOW_S},
        )
    else:
        val = await session.scalar(
            text(
                """
                SELECT COUNT(*)
                FROM ball_commentary bc
                WHERE bc.stream_id = :sid
                  AND (
                    (bc.status IN ('pending', 'delayed') AND bc.next_attempt_at
                     <= clock_timestamp())
                    OR (bc.status = 'in_progress'
                        AND bc.claimed_at < clock_timestamp() - make_interval(secs => :expire_s))
                  )
                """
            ),
            {"sid": live.STREAM_ID, "expire_s": CLAIM_EXPIRE_S},
        )
    return int(val or 0)


async def reset_stale_claims(session: AsyncSession, *, expire_s: float = CLAIM_EXPIRE_S) -> int:
    result = await session.execute(
        text(
            """
            UPDATE ball_commentary
            SET status = 'pending',
                claim_token = NULL,
                claimed_at = NULL,
                next_attempt_at = clock_timestamp()
            WHERE stream_id = :sid
              AND status = 'in_progress'
              AND claimed_at < clock_timestamp() - make_interval(secs => :expire_s)
            """
        ),
        {"sid": live.STREAM_ID, "expire_s": float(expire_s)},
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def claim_jobs(
    session: AsyncSession,
    *,
    limit: int,
    prefer_oldest: bool = False,
    live_lane: bool = True,
) -> list[ClaimedJob]:
    """Claim up to `limit` due commentary jobs using `FOR UPDATE SKIP LOCKED` and a fresh token.

    Automatically reclaims expired `in_progress` rows. Releases locks when the transaction ends.
    """
    claim_token = uuid.uuid4()
    order_sql = "bc.seq ASC" if prefer_oldest else "bc.seq DESC"
    lane_sql = (
        "AND b.created_at >= clock_timestamp() - make_interval(secs => :live_s)"
        if live_lane
        else "AND b.created_at < clock_timestamp() - make_interval(secs => :live_s)"
    )
    rows = (
        await session.execute(
            text(
                f"""
                WITH picked AS (
                  SELECT bc.stream_id, bc.seq, bc.status AS prev_status
                  FROM ball_commentary bc
                  JOIN balls b ON b.stream_id = bc.stream_id AND b.seq = bc.seq
                  WHERE bc.stream_id = :sid
                    AND (
                      (bc.status IN ('pending', 'delayed') AND bc.next_attempt_at
                     <= clock_timestamp())
                      OR (bc.status = 'in_progress'
                          AND bc.claimed_at < clock_timestamp() - make_interval(secs => :expire_s))
                    )
                    {lane_sql}
                  ORDER BY {order_sql}
                  LIMIT :limit
                  FOR UPDATE OF bc SKIP LOCKED
                ),
                upd AS (
                  UPDATE ball_commentary bc
                  SET status = 'in_progress',
                      attempts = bc.attempts + 1,
                      claim_token = :token,
                      claimed_at = clock_timestamp()
                  FROM picked p
                  WHERE bc.stream_id = p.stream_id AND bc.seq = p.seq
                  RETURNING bc.seq, bc.cycle_id, bc.attempts, bc.permanent_failures,
                            p.prev_status, bc.claim_token
                )
                SELECT u.seq, u.cycle_id, mc.cycle_no, u.attempts, u.permanent_failures,
                       u.prev_status, u.claim_token, b.payload::text
                FROM upd u
                JOIN balls b ON b.stream_id = :sid AND b.seq = u.seq
                JOIN match_cycles mc ON mc.id = u.cycle_id
                ORDER BY u.seq ASC
                """  # noqa: S608
            ),
            {
                "sid": live.STREAM_ID,
                "expire_s": CLAIM_EXPIRE_S,
                "live_s": LIVE_LANE_WINDOW_S,
                "limit": max(1, limit),
                "token": claim_token,
            },
        )
    ).all()
    jobs: list[ClaimedJob] = []
    for r in rows:
        jobs.append(
            ClaimedJob(
                seq=int(r[0]),
                cycle_id=int(r[1]),
                cycle_no=int(r[2]),
                attempts=int(r[3]),
                permanent_failures=int(r[4]),
                prev_status=str(r[5]),
                claim_token=r[6],
                payload=json.loads(str(r[7])),
            )
        )
    return jobs


async def list_due_live_payloads(
    session: AsyncSession, *, limit: int = 32
) -> list[tuple[int, dict[str, Any]]]:
    """Return due live-lane `(seq, payload)` rows without taking row locks."""
    rows = (
        await session.execute(
            text(
                """
                SELECT bc.seq, b.payload::text
                FROM ball_commentary bc
                JOIN balls b ON b.stream_id = bc.stream_id AND b.seq = bc.seq
                WHERE bc.stream_id = :sid
                  AND (
                    (bc.status IN ('pending', 'delayed') AND bc.next_attempt_at
                     <= clock_timestamp())
                    OR (bc.status = 'in_progress'
                        AND bc.claimed_at < clock_timestamp() - make_interval(secs => :expire_s))
                  )
                  AND b.created_at >= clock_timestamp() - make_interval(secs => :live_s)
                ORDER BY bc.seq ASC
                LIMIT :limit
                """
            ),
            {
                "sid": live.STREAM_ID,
                "expire_s": CLAIM_EXPIRE_S,
                "live_s": LIVE_LANE_WINDOW_S,
                "limit": max(1, limit),
            },
        )
    ).all()
    return [(int(r[0]), json.loads(str(r[1]))) for r in rows]


async def claim_jobs_by_seqs(
    session: AsyncSession, *, seqs: list[int], live_lane: bool = True
) -> list[ClaimedJob]:
    """Claim specific due commentary jobs using `FOR UPDATE SKIP LOCKED` and a fresh token."""
    if not seqs:
        return []
    claim_token = uuid.uuid4()
    lane_sql = (
        "AND b.created_at >= clock_timestamp() - make_interval(secs => :live_s)"
        if live_lane
        else "AND b.created_at < clock_timestamp() - make_interval(secs => :live_s)"
    )
    rows = (
        await session.execute(
            text(
                f"""
                WITH picked AS (
                  SELECT bc.stream_id, bc.seq, bc.status AS prev_status
                  FROM ball_commentary bc
                  JOIN balls b ON b.stream_id = bc.stream_id AND b.seq = bc.seq
                  WHERE bc.stream_id = :sid
                    AND bc.seq = ANY(:seqs)
                    AND (
                      (bc.status IN ('pending', 'delayed') AND bc.next_attempt_at
                       <= clock_timestamp())
                      OR (bc.status = 'in_progress'
                          AND bc.claimed_at < clock_timestamp() - make_interval(secs => :expire_s))
                    )
                    {lane_sql}
                  ORDER BY bc.seq ASC
                  FOR UPDATE OF bc SKIP LOCKED
                ),
                upd AS (
                  UPDATE ball_commentary bc
                  SET status = 'in_progress',
                      attempts = bc.attempts + 1,
                      claim_token = :token,
                      claimed_at = clock_timestamp()
                  FROM picked p
                  WHERE bc.stream_id = p.stream_id AND bc.seq = p.seq
                  RETURNING bc.seq, bc.cycle_id, bc.attempts, bc.permanent_failures,
                            p.prev_status, bc.claim_token
                )
                SELECT u.seq, u.cycle_id, mc.cycle_no, u.attempts, u.permanent_failures,
                       u.prev_status, u.claim_token, b.payload::text
                FROM upd u
                JOIN balls b ON b.stream_id = :sid AND b.seq = u.seq
                JOIN match_cycles mc ON mc.id = u.cycle_id
                ORDER BY u.seq ASC
                """  # noqa: S608
            ),
            {
                "sid": live.STREAM_ID,
                "seqs": seqs,
                "expire_s": CLAIM_EXPIRE_S,
                "live_s": LIVE_LANE_WINDOW_S,
                "token": claim_token,
            },
        )
    ).all()
    return [
        ClaimedJob(
            seq=int(r[0]),
            cycle_id=int(r[1]),
            cycle_no=int(r[2]),
            attempts=int(r[3]),
            permanent_failures=int(r[4]),
            prev_status=str(r[5]),
            claim_token=r[6],
            payload=json.loads(str(r[7])),
        )
        for r in rows
    ]


async def mark_ready(
    session: AsyncSession,
    *,
    seq: int,
    claim_token: uuid.UUID,
    commentary_text: str,
    provider: str,
    model: str,
    latency_ms: int,
    outbox_frame: str,
) -> int | None:
    """Persist validated commentary iff our claim token still owns this job."""
    updated_seq = await session.scalar(
        text(
            """
            UPDATE ball_commentary
            SET status = 'ready',
                text = :txt,
                provider = :provider,
                model = :model,
                latency_ms = :lat,
                last_error = NULL,
                claim_token = NULL,
                claimed_at = NULL,
                ready_at = clock_timestamp()
            WHERE stream_id = :sid
              AND seq = :seq
              AND status = 'in_progress'
              AND claim_token = :token
            RETURNING seq
            """
        ),
        {
            "sid": live.STREAM_ID,
            "seq": seq,
            "token": claim_token,
            "txt": commentary_text,
            "provider": provider,
            "model": model,
            "lat": max(0, latency_ms),
        },
    )
    if updated_seq is None:
        return None
    return await live.insert_outbox(session, "commentary", outbox_frame)


async def mark_validation_fallback(
    session: AsyncSession,
    *,
    seq: int,
    claim_token: uuid.UUID,
    commentary_text: str,
    latency_ms: int,
    error_code: str,
    max_permanent: int = 5,
    outbox_frame: str,
) -> int | None:
    """Persist grounded deterministic fallback after validation failure iff claim token owns row.

    Retains `last_error` and increments `permanent_failures` for observability while ensuring
    `status = 'ready'`, `provider = 'deterministic'`, and `model = 'validation_fallback'`.
    """
    updated_seq = await session.scalar(
        text(
            """
            UPDATE ball_commentary
            SET status = 'ready',
                text = :txt,
                provider = 'deterministic',
                model = 'validation_fallback',
                latency_ms = :lat,
                permanent_failures = LEAST(permanent_failures + 1, :max_p),
                last_error = :err,
                claim_token = NULL,
                claimed_at = NULL,
                ready_at = clock_timestamp()
            WHERE stream_id = :sid
              AND seq = :seq
              AND status = 'in_progress'
              AND claim_token = :token
            RETURNING seq
            """
        ),
        {
            "sid": live.STREAM_ID,
            "seq": seq,
            "token": claim_token,
            "txt": commentary_text,
            "lat": max(0, latency_ms),
            "max_p": max(1, min(max_permanent, 5)),
            "err": error_code[:80],
        },
    )
    if updated_seq is None:
        return None
    return await live.insert_outbox(session, "commentary", outbox_frame)


async def list_validation_unavailable(
    session: AsyncSession, *, limit: int = 500
) -> list[tuple[int, int, str, dict[str, Any]]]:
    """Return `(seq, cycle_no, last_error, payload)` rows stuck unavailable on validation errors."""
    rows = (
        await session.execute(
            text(
                """
                SELECT bc.seq, mc.cycle_no, bc.last_error, b.payload::text
                FROM ball_commentary bc
                JOIN balls b ON b.stream_id = bc.stream_id AND b.seq = bc.seq
                JOIN match_cycles mc ON mc.id = bc.cycle_id
                WHERE bc.stream_id = :sid
                  AND bc.status = 'unavailable'
                  AND bc.last_error LIKE 'validation:%'
                ORDER BY bc.seq ASC
                LIMIT :limit
                """
            ),
            {"sid": live.STREAM_ID, "limit": max(1, limit)},
        )
    ).all()
    return [(int(r[0]), int(r[1]), str(r[2] or ""), json.loads(str(r[3]))) for r in rows]


async def repair_validation_unavailable_row(
    session: AsyncSession,
    *,
    seq: int,
    commentary_text: str,
    outbox_frame: str,
) -> int | None:
    """Idempotently repair one validation-unavailable row with deterministic commentary."""
    updated_seq = await session.scalar(
        text(
            """
            UPDATE ball_commentary
            SET status = 'ready',
                text = :txt,
                provider = 'deterministic',
                model = 'validation_fallback',
                latency_ms = 0,
                claim_token = NULL,
                claimed_at = NULL,
                ready_at = clock_timestamp()
            WHERE stream_id = :sid
              AND seq = :seq
              AND status = 'unavailable'
              AND last_error LIKE 'validation:%'
            RETURNING seq
            """
        ),
        {
            "sid": live.STREAM_ID,
            "seq": seq,
            "txt": commentary_text,
        },
    )
    if updated_seq is None:
        return None
    return await live.insert_outbox(session, "commentary", outbox_frame)


async def mark_delayed(
    session: AsyncSession,
    *,
    seq: int,
    claim_token: uuid.UUID,
    error_code: str,
    backoff_s: float,
    outbox_frame: str | None = None,
) -> int | None:
    """Mark job delayed for temporary provider failures (never increments permanent_failures)."""
    updated_seq = await session.scalar(
        text(
            """
            UPDATE ball_commentary
            SET status = 'delayed',
                last_error = :err,
                claim_token = NULL,
                claimed_at = NULL,
                next_attempt_at = clock_timestamp() + make_interval(secs => :backoff)
            WHERE stream_id = :sid
              AND seq = :seq
              AND status = 'in_progress'
              AND claim_token = :token
            RETURNING seq
            """
        ),
        {
            "sid": live.STREAM_ID,
            "seq": seq,
            "token": claim_token,
            "err": error_code[:80],
            "backoff": max(1.0, float(backoff_s)),
        },
    )
    if updated_seq is None or outbox_frame is None:
        return None
    return await live.insert_outbox(session, "commentary", outbox_frame)


async def mark_permanent_failure(
    session: AsyncSession,
    *,
    seq: int,
    claim_token: uuid.UUID,
    error_code: str,
    max_permanent: int = 5,
    retry_backoff_s: float = 5.0,
    unavailable_frame: str | None = None,
) -> tuple[str, int | None] | None:
    """Increment permanent_failures; transition to `unavailable` at threshold."""
    row = (
        await session.execute(
            text(
                """
                UPDATE ball_commentary
                SET permanent_failures = LEAST(permanent_failures + 1, :max_p),
                    status = CASE WHEN permanent_failures + 1 >= :max_p
                                  THEN 'unavailable' ELSE 'delayed' END,
                    last_error = :err,
                    claim_token = NULL,
                    claimed_at = NULL,
                    next_attempt_at = CASE WHEN permanent_failures + 1 >= :max_p
                                           THEN next_attempt_at
                                           ELSE clock_timestamp() + make_interval(secs => :backoff)
                                      END
                WHERE stream_id = :sid
                  AND seq = :seq
                  AND status = 'in_progress'
                  AND claim_token = :token
                RETURNING status
                """
            ),
            {
                "sid": live.STREAM_ID,
                "seq": seq,
                "token": claim_token,
                "err": error_code[:80],
                "max_p": max(1, min(max_permanent, 5)),
                "backoff": max(1.0, float(retry_backoff_s)),
            },
        )
    ).first()
    if row is None:
        return None
    new_status = str(row[0])
    outbox_id = None
    if new_status == "unavailable" and unavailable_frame is not None:
        outbox_id = await live.insert_outbox(session, "commentary", unavailable_frame)
    return new_status, outbox_id


async def requeue_job(session: AsyncSession, *, seq: int) -> bool:
    """Admin requeue: return an unavailable/delayed job to `pending`."""
    updated = await session.scalar(
        text(
            """
            UPDATE ball_commentary
            SET status = 'pending',
                permanent_failures = 0,
                claim_token = NULL,
                claimed_at = NULL,
                last_error = NULL,
                next_attempt_at = clock_timestamp()
            WHERE stream_id = :sid
              AND seq = :seq
              AND status IN ('unavailable', 'delayed')
            RETURNING seq
            """
        ),
        {"sid": live.STREAM_ID, "seq": seq},
    )
    return updated is not None


async def fetch_commentary_map(
    session: AsyncSession, seqs: list[int]
) -> dict[int, tuple[str, str | None, int]]:
    """Single batched lookup: `{seq: (status, text, cycle_no)}` (zero N+1 queries)."""
    if not seqs:
        return {}
    rows = await session.execute(
        text(
            """
            SELECT bc.seq, bc.status, bc.text, mc.cycle_no
            FROM ball_commentary bc
            JOIN match_cycles mc ON mc.id = bc.cycle_id
            WHERE bc.stream_id = :sid AND bc.seq = ANY(:seqs)
            """
        ),
        {"sid": live.STREAM_ID, "seqs": seqs},
    )
    return {int(r[0]): (str(r[1]), r[2], int(r[3])) for r in rows}


async def hydrate_ball_rows(
    session: AsyncSession, rows: list[tuple[int, str]]
) -> list[tuple[int, str]]:
    """Overlay latest commentary status/text onto stored ball JSON without mutating DB facts."""
    if not rows:
        return rows
    seqs = [s for s, _ in rows]
    cmap = await fetch_commentary_map(session, seqs)
    hydrated: list[tuple[int, str]] = []
    for seq, payload_text in rows:
        info = cmap.get(seq)
        if info is None:
            hydrated.append((seq, payload_text))
            continue
        status, text_val, _ = info
        if status == "pending" and text_val is None:
            hydrated.append((seq, payload_text))
            continue
        obj = json.loads(payload_text)
        obj["commentary"] = text_val
        obj["commentaryStatus"] = status
        hydrated.append((seq, json.dumps(obj, separators=(",", ":"), ensure_ascii=False)))
    return hydrated


async def commentary_stats(session: AsyncSession) -> dict[str, Any]:
    """Bounded operational aggregate counts using partial indexes."""
    row = (
        await session.execute(
            text(
                """
                SELECT
                  COUNT(*) FILTER (WHERE status = 'pending')::int AS pending,
                  COUNT(*) FILTER (WHERE status = 'in_progress')::int AS claimed,
                  COUNT(*) FILTER (WHERE status = 'delayed')::int AS delayed,
                  COUNT(*) FILTER (WHERE status = 'unavailable')::int AS unavailable,
                  COUNT(*) FILTER (WHERE status = 'ready')::int AS ready,
                  EXTRACT(EPOCH FROM (
                    clock_timestamp() - MIN(b.created_at)
                      FILTER (WHERE bc.status IN ('pending', 'delayed', 'in_progress'))
                  ))::float8 AS oldest_pending_s
                FROM ball_commentary bc
                LEFT JOIN balls b ON b.stream_id = bc.stream_id AND b.seq = bc.seq
                WHERE bc.stream_id = :sid
                """
            ),
            {"sid": live.STREAM_ID},
        )
    ).one()
    return {
        "pending": int(row.pending),
        "claimed": int(row.claimed),
        "delayed": int(row.delayed),
        "unavailable": int(row.unavailable),
        "ready": int(row.ready),
        "oldestPendingAgeS": (
            round(float(row.oldest_pending_s), 1) if row.oldest_pending_s is not None else None
        ),
    }
