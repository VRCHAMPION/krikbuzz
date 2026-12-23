"""SQL repository for persistent fan chat, rolling 10-second rate limiting, and history.

Locking notes:
- `reserve_slot` locks ONLY the submitting user's `users` row (`FOR UPDATE`), serializing
  concurrent attempts from the same account without blocking other users or ball ticks.
- `approve_message` acquires a transaction-scoped advisory lock (`pg_advisory_xact_lock`)
  keyed by stream_id to allocate a gap-free, commit-ordered `approved_seq`. Because the lock
  is released on commit, concurrent approvals never publish out of commit order and never
  contend with `match_streams FOR UPDATE` used by the cricket delivery simulator.
"""

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from krikbuzz.infra.db import live

CHAT_WINDOW_S = 10.0
CHAT_MAX_PER_WINDOW = 5
# Arbitrary fixed namespace integer for chat approved_seq advisory lock.
_CHAT_SEQ_LOCK_NS = 70801


@dataclass(frozen=True, slots=True)
class ReservedSlot:
    message_id: int
    cycle_id: int | None
    received_at: datetime


@dataclass(frozen=True, slots=True)
class RateLimitExceeded:
    retry_after_s: int


@dataclass(frozen=True, slots=True)
class ChatMessageRow:
    id: int
    stream_id: int
    cycle_no: int | None
    user_id: uuid.UUID
    user_name: str
    text: str
    approved_seq: int
    received_at: datetime
    decided_at: datetime


@dataclass(frozen=True, slots=True)
class ChatHistoryPage:
    rows: list[ChatMessageRow]
    has_more: bool


def _to_row(r: object) -> ChatMessageRow:
    # Typed helper for SQLAlchemy RowMapping / positional Row objects.
    row = r
    return ChatMessageRow(
        id=int(row.id),  # type: ignore[attr-defined]
        stream_id=int(row.stream_id),  # type: ignore[attr-defined]
        cycle_no=int(row.cycle_no) if row.cycle_no is not None else None,  # type: ignore[attr-defined]
        user_id=row.user_id,  # type: ignore[attr-defined]
        user_name=str(row.user_name),  # type: ignore[attr-defined]
        text=str(row.text),  # type: ignore[attr-defined]
        approved_seq=int(row.approved_seq),  # type: ignore[attr-defined]
        received_at=row.received_at,  # type: ignore[attr-defined]
        decided_at=row.decided_at,  # type: ignore[attr-defined]
    )


async def reserve_slot(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    message_text: str,
    window_s: float = CHAT_WINDOW_S,
    max_per_window: int = CHAT_MAX_PER_WINDOW,
) -> ReservedSlot | RateLimitExceeded:
    """Atomically check the rolling 10-second window and insert a `pending` reservation.

    Must run inside an explicit transaction. Releases immediately on commit/rollback so
    no database connection or row lock is held while waiting for the LLM provider.
    """
    locked = await session.scalar(
        text("SELECT id FROM users WHERE id = :uid FOR UPDATE"),
        {"uid": user_id},
    )
    if locked is None:
        raise ValueError("User not found during chat reservation")

    window_row = (
        await session.execute(
            text(
                """
                SELECT
                  COUNT(*)::int AS cnt,
                  MIN(received_at) AS oldest,
                  clock_timestamp() AS now_ts
                FROM chat_messages
                WHERE user_id = :uid
                  AND status IN ('pending', 'approved', 'rejected')
                  AND received_at > clock_timestamp() - make_interval(secs => :window_s)
                """
            ),
            {"uid": user_id, "window_s": float(window_s)},
        )
    ).one()

    cnt = int(window_row.cnt)
    if cnt >= max_per_window:
        oldest: datetime = window_row.oldest
        now_ts: datetime = window_row.now_ts
        expires_at = oldest + timedelta(seconds=window_s)
        remaining = max(0.001, (expires_at - now_ts).total_seconds())
        return RateLimitExceeded(retry_after_s=max(1, math.ceil(remaining)))

    cycle_id = await session.scalar(
        text("SELECT cycle_id FROM match_streams WHERE id = :sid"),
        {"sid": live.STREAM_ID},
    )
    inserted = (
        await session.execute(
            text(
                """
                INSERT INTO chat_messages (stream_id, cycle_id, user_id, text, status, received_at)
                VALUES (:sid, :cid, :uid, :txt, 'pending', clock_timestamp())
                RETURNING id, cycle_id, received_at
                """
            ),
            {"sid": live.STREAM_ID, "cid": cycle_id, "uid": user_id, "txt": message_text},
        )
    ).one()
    return ReservedSlot(
        message_id=int(inserted.id),
        cycle_id=int(inserted.cycle_id) if inserted.cycle_id is not None else None,
        received_at=inserted.received_at,
    )


async def approve_message(
    session: AsyncSession,
    *,
    message_id: int,
    provider: str,
    latency_ms: int,
    outbox_frame_builder: object,
) -> tuple[ChatMessageRow, int, str] | None:
    """Transition a `pending` reservation to `approved`, allocate commit-ordered `approved_seq`,
    and insert the `chat` outbox row in the same transaction.

    Returns `(row, outbox_id, frame)` or `None` if the reservation is no longer pending.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :sid)"),
        {"ns": _CHAT_SEQ_LOCK_NS, "sid": live.STREAM_ID},
    )
    next_seq = await session.scalar(
        text(
            """
            SELECT COALESCE(MAX(approved_seq), 0) + 1
            FROM chat_messages
            WHERE stream_id = :sid AND status = 'approved'
            """
        ),
        {"sid": live.STREAM_ID},
    )
    seq_val = int(next_seq or 1)

    updated = (
        await session.execute(
            text(
                """
                WITH upd AS (
                  UPDATE chat_messages
                  SET status = 'approved',
                      category = 'none',
                      provider = :provider,
                      latency_ms = :latency_ms,
                      approved_seq = :seq,
                      decided_at = clock_timestamp()
                  WHERE id = :mid AND status = 'pending'
                  RETURNING id, stream_id, cycle_id, user_id, text, approved_seq,
                            received_at, decided_at
                )
                SELECT u.id, u.stream_id, mc.cycle_no, u.user_id, usr.name AS user_name,
                       u.text, u.approved_seq, u.received_at, u.decided_at
                FROM upd u
                JOIN users usr ON usr.id = u.user_id
                LEFT JOIN match_cycles mc ON mc.id = u.cycle_id
                """
            ),
            {
                "mid": message_id,
                "provider": provider,
                "latency_ms": max(0, latency_ms),
                "seq": seq_val,
            },
        )
    ).first()
    if updated is None:
        return None
    row = _to_row(updated)
    frame_str: str = outbox_frame_builder(row)  # type: ignore[operator]
    outbox_id = await live.insert_outbox(session, "chat", frame_str)
    return row, outbox_id, frame_str


async def reject_message(
    session: AsyncSession,
    *,
    message_id: int,
    category: str,
    provider: str,
    latency_ms: int,
) -> bool:
    """Record a moderation rejection so the attempt remains counted in the 10-second window."""
    result = await session.execute(
        text(
            """
            UPDATE chat_messages
            SET status = 'rejected',
                category = :category,
                provider = :provider,
                latency_ms = :latency_ms,
                decided_at = clock_timestamp()
            WHERE id = :mid AND status = 'pending'
            """
        ),
        {
            "mid": message_id,
            "category": category,
            "provider": provider,
            "latency_ms": max(0, latency_ms),
        },
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def release_slot(session: AsyncSession, *, message_id: int) -> bool:
    """Delete an in-flight `pending` reservation after a 503 so outages don't consume quota."""
    result = await session.execute(
        text("DELETE FROM chat_messages WHERE id = :mid AND status = 'pending'"),
        {"mid": message_id},
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def list_approved_history(
    session: AsyncSession,
    *,
    limit: int = 50,
    before_id: int | None = None,
    after_cursor: int | None = None,
) -> ChatHistoryPage:
    """Fetch bounded approved chat history in chronological (ascending `approved_seq`) order."""
    fetch_limit = max(1, min(limit, 100)) + 1

    if after_cursor is not None:
        result = await session.execute(
            text(
                """
                SELECT m.id, m.stream_id, mc.cycle_no, m.user_id, usr.name AS user_name,
                       m.text, m.approved_seq, m.received_at, m.decided_at
                FROM chat_messages m
                JOIN users usr ON usr.id = m.user_id
                LEFT JOIN match_cycles mc ON mc.id = m.cycle_id
                WHERE m.stream_id = :sid
                  AND m.status = 'approved'
                  AND m.approved_seq > :after_cursor
                ORDER BY m.approved_seq ASC
                LIMIT :limit
                """
            ),
            {"sid": live.STREAM_ID, "after_cursor": after_cursor, "limit": fetch_limit},
        )
        rows = [_to_row(r) for r in result]
        has_more = len(rows) > limit
        return ChatHistoryPage(rows=rows[:limit], has_more=has_more)

    if before_id is not None:
        cursor_seq = await session.scalar(
            text(
                """
                SELECT approved_seq
                FROM chat_messages
                WHERE id = :bid AND stream_id = :sid AND status = 'approved'
                """
            ),
            {"bid": before_id, "sid": live.STREAM_ID},
        )
        if cursor_seq is None:
            return ChatHistoryPage(rows=[], has_more=False)
        result = await session.execute(
            text(
                """
                SELECT m.id, m.stream_id, mc.cycle_no, m.user_id, usr.name AS user_name,
                       m.text, m.approved_seq, m.received_at, m.decided_at
                FROM chat_messages m
                JOIN users usr ON usr.id = m.user_id
                LEFT JOIN match_cycles mc ON mc.id = m.cycle_id
                WHERE m.stream_id = :sid
                  AND m.status = 'approved'
                  AND m.approved_seq < :cursor_seq
                ORDER BY m.approved_seq DESC
                LIMIT :limit
                """
            ),
            {"sid": live.STREAM_ID, "cursor_seq": int(cursor_seq), "limit": fetch_limit},
        )
        rows = [_to_row(r) for r in result]
        has_more = len(rows) > limit
        page = rows[:limit]
        page.reverse()
        return ChatHistoryPage(rows=page, has_more=has_more)

    result = await session.execute(
        text(
            """
            SELECT m.id, m.stream_id, mc.cycle_no, m.user_id, usr.name AS user_name,
                   m.text, m.approved_seq, m.received_at, m.decided_at
            FROM chat_messages m
            JOIN users usr ON usr.id = m.user_id
            LEFT JOIN match_cycles mc ON mc.id = m.cycle_id
            WHERE m.stream_id = :sid AND m.status = 'approved'
            ORDER BY m.approved_seq DESC
            LIMIT :limit
            """
        ),
        {"sid": live.STREAM_ID, "limit": fetch_limit},
    )
    rows = [_to_row(r) for r in result]
    has_more = len(rows) > limit
    page = rows[:limit]
    page.reverse()
    return ChatHistoryPage(rows=page, has_more=has_more)


async def cleanup_expired(
    session: AsyncSession,
    *,
    pending_older_than_s: int = 60,
    rejected_text_days: int = 7,
    batch_limit: int = 500,
) -> tuple[int, int]:
    """Bounded maintenance cleanup: drop stale pending reservations and redact old rejected text."""
    deleted_pending = await session.execute(
        text(
            """
            DELETE FROM chat_messages
            WHERE id IN (
              SELECT id FROM chat_messages
              WHERE status = 'pending'
                AND received_at < clock_timestamp() - make_interval(secs => :age_s)
              ORDER BY received_at ASC
              LIMIT :lim
            )
            """
        ),
        {"age_s": float(pending_older_than_s), "lim": batch_limit},
    )
    redacted_rejected = await session.execute(
        text(
            """
            UPDATE chat_messages
            SET text = NULL
            WHERE id IN (
              SELECT id FROM chat_messages
              WHERE status = 'rejected'
                AND text IS NOT NULL
                AND decided_at < clock_timestamp() - make_interval(days => :days)
              ORDER BY decided_at ASC
              LIMIT :lim
            )
            """
        ),
        {"days": rejected_text_days, "lim": batch_limit},
    )
    return int(deleted_pending.rowcount or 0), int(redacted_rejected.rowcount or 0)  # type: ignore[attr-defined]


async def moderation_stats_last_hour(session: AsyncSession) -> dict[str, int]:
    row = (
        await session.execute(
            text(
                """
                SELECT
                  COUNT(*) FILTER (WHERE status = 'approved')::int AS approved,
                  COUNT(*) FILTER (WHERE status = 'rejected')::int AS rejected,
                  COUNT(*) FILTER (WHERE status = 'pending')::int AS pending
                FROM chat_messages
                WHERE received_at > clock_timestamp() - interval '1 hour'
                """
            )
        )
    ).one()
    return {
        "approved": int(row.approved),
        "rejected": int(row.rejected),
        "pending": int(row.pending),
    }
