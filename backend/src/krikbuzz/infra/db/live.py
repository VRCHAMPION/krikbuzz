"""SQL for the live match stream. Plain SQL on purpose: these statements run once per delivery
and their locking behaviour (FOR UPDATE / FOR SHARE) is part of the design.

Lock order, always: match_streams row, then simulator_leases row. Lease renewal only touches
the lease row, so no cycle is possible.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

STREAM_ID = 1
PUBLIC_ID = "demo"


@dataclass(frozen=True, slots=True)
class StreamRow:
    id: int
    public_id: str
    simulated: bool
    root_seed: int
    last_seq: int
    cycle_id: int | None
    innings: int
    next_over_no: int
    interval_ms: int
    last_ball_at: datetime | None
    db_now: datetime
    age_s: float | None  # seconds since the last delivery, by the database clock


@dataclass(frozen=True, slots=True)
class CycleRow:
    id: int
    cycle_no: int
    status: str
    first_seq: int
    last_seq: int | None
    seed: int
    state: dict[str, Any]
    result: dict[str, Any] | None
    started_at: datetime


_STREAM_COLUMNS = """
    id, public_id, simulated, root_seed, last_seq, cycle_id, innings, next_over_no,
    interval_ms, last_ball_at,
    clock_timestamp() AS db_now,
    EXTRACT(EPOCH FROM (clock_timestamp() - last_ball_at))::float8 AS age_s
"""


def _stream(row: Any) -> StreamRow:
    return StreamRow(*row)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _cycle(row: Any) -> CycleRow:
    return CycleRow(
        id=row.id,
        cycle_no=row.cycle_no,
        status=row.status,
        first_seq=row.first_seq,
        last_seq=row.last_seq,
        seed=int(row.seed),
        state=_json(row.state),
        result=_json(row.result),
        started_at=row.started_at,
    )


_CYCLE_COLUMNS = "id, cycle_no, status, first_seq, last_seq, seed, state, result, started_at"


async def ensure_stream(session: AsyncSession, *, root_seed: int, interval_ms: int) -> None:
    """Create the demo stream and its lease row. Safe to run any number of times at once."""
    await session.execute(
        text(
            "INSERT INTO match_streams (id, public_id, root_seed, interval_ms) "
            "VALUES (:id, :public_id, :seed, :interval) ON CONFLICT DO NOTHING"
        ),
        {"id": STREAM_ID, "public_id": PUBLIC_ID, "seed": root_seed, "interval": interval_ms},
    )
    await session.execute(
        text("INSERT INTO simulator_leases (stream_id) VALUES (:id) ON CONFLICT DO NOTHING"),
        {"id": STREAM_ID},
    )


async def set_local_timeouts(
    session: AsyncSession, lock_ms: int = 1000, stmt_ms: int = 2000
) -> None:
    await session.execute(
        text(
            "SELECT set_config('lock_timeout', :l, true), set_config('statement_timeout', :s, true)"
        ),
        {"l": str(lock_ms), "s": str(stmt_ms)},
    )


async def lock_stream(session: AsyncSession) -> StreamRow:
    row = (
        await session.execute(
            text(f"SELECT {_STREAM_COLUMNS} FROM match_streams WHERE id = :id FOR UPDATE"),  # noqa: S608
            {"id": STREAM_ID},
        )
    ).one()
    return _stream(row)


async def lock_stream_shared(session: AsyncSession) -> StreamRow:
    """Shared lock on the stream row (conflicts with FOR UPDATE used by tick and new_match)."""
    row = (
        await session.execute(
            text(f"SELECT {_STREAM_COLUMNS} FROM match_streams WHERE id = :id FOR SHARE"),  # noqa: S608
            {"id": STREAM_ID},
        )
    ).one()
    return _stream(row)


async def read_stream(session: AsyncSession) -> StreamRow | None:
    row = (
        await session.execute(
            text(f"SELECT {_STREAM_COLUMNS} FROM match_streams WHERE id = :id"),  # noqa: S608
            {"id": STREAM_ID},
        )
    ).first()
    return _stream(row) if row else None


async def get_cycle(session: AsyncSession, cycle_id: int) -> CycleRow:
    row = (
        await session.execute(
            text(f"SELECT {_CYCLE_COLUMNS} FROM match_cycles WHERE id = :id"),  # noqa: S608
            {"id": cycle_id},
        )
    ).one()
    return _cycle(row)


async def insert_cycle(
    session: AsyncSession,
    *,
    cycle_no: int,
    team_a_id: str,
    team_b_id: str,
    toss_winner_id: str,
    toss_decision: str,
    batting_first_id: str,
    seed: int,
    first_seq: int,
    state: dict[str, Any],
) -> int:
    value = await session.scalar(
        text(
            """
            INSERT INTO match_cycles (stream_id, cycle_no, team_a_id, team_b_id, toss_winner_id,
              toss_decision, batting_first_id, seed, first_seq, state)
            VALUES (:stream, :no, :a, :b, :toss, :decision, :first, :seed, :first_seq,
              CAST(:state AS json))
            RETURNING id
            """
        ),
        {
            "stream": STREAM_ID,
            "no": cycle_no,
            "a": team_a_id,
            "b": team_b_id,
            "toss": toss_winner_id,
            "decision": toss_decision,
            "first": batting_first_id,
            "seed": seed,
            "first_seq": first_seq,
            "state": json.dumps(state, separators=(",", ":")),
        },
    )
    assert value is not None
    return int(value)


async def save_cycle_state(session: AsyncSession, cycle_id: int, state: dict[str, Any]) -> None:
    await session.execute(
        text("UPDATE match_cycles SET state = CAST(:state AS json) WHERE id = :id"),
        {"id": cycle_id, "state": json.dumps(state, separators=(",", ":"))},
    )


async def finish_cycle(
    session: AsyncSession,
    cycle_id: int,
    *,
    status: str,
    last_seq: int | None,
    result: dict[str, Any] | None,
    state: dict[str, Any] | None = None,
) -> None:
    await session.execute(
        text(
            """
            UPDATE match_cycles SET status = :status, last_seq = :last_seq,
              result = CAST(:result AS json), ended_at = clock_timestamp(),
              state = COALESCE(CAST(:state AS json), state)
            WHERE id = :id
            """
        ),
        {
            "id": cycle_id,
            "status": status,
            "last_seq": last_seq,
            "result": json.dumps(result) if result is not None else None,
            "state": json.dumps(state, separators=(",", ":")) if state is not None else None,
        },
    )


async def insert_ball(session: AsyncSession, row: dict[str, Any], payload_text: str) -> None:
    await session.execute(
        text(
            """
            INSERT INTO balls (stream_id, seq, cycle_id, innings, over_no, ball_in_over,
              legal_in_over, legal_in_innings, is_legal, batting_team_id, batter_id, non_striker_id,
              bowler_id, runs_bat, extra_type, extra_runs, total_runs, boundary, is_free_hit,
              wicket_kind, player_out_id, score_runs, score_wickets, innings_end, ends_cycle,
              created_at, payload)
            VALUES (:stream_id, :seq, :cycle_id, :innings, :over_no, :ball_in_over,
              :legal_in_over, :legal_in_innings, :is_legal, :batting_team_id, :batter_id,
              :non_striker_id, :bowler_id, :runs_bat, :extra_type, :extra_runs, :total_runs,
              :boundary, :is_free_hit, :wicket_kind, :player_out_id, :score_runs, :score_wickets,
              :innings_end, :ends_cycle, :created_at, CAST(:payload AS json))
            """
        ),
        {**row, "payload": payload_text},
    )
    await session.execute(
        text(
            "INSERT INTO ball_commentary (stream_id, seq, cycle_id) "
            "VALUES (:stream_id, :seq, :cycle_id)"
        ),
        {"stream_id": row["stream_id"], "seq": row["seq"], "cycle_id": row["cycle_id"]},
    )


async def update_stream(
    session: AsyncSession,
    *,
    last_seq: int,
    cycle_id: int,
    last_ball_at: datetime | None,
    innings: int | None = None,
    next_over_no: int | None = None,
    interval_ms: int | None = None,
) -> None:
    await session.execute(
        text(
            """
            UPDATE match_streams SET last_seq = :last_seq, cycle_id = :cycle_id,
              innings = COALESCE(:innings, innings),
              next_over_no = COALESCE(:next_over_no, next_over_no),
              last_ball_at = COALESCE(:last_ball_at, last_ball_at),
              interval_ms = COALESCE(:interval_ms, interval_ms), updated_at = now()
            WHERE id = :id
            """
        ),
        {
            "id": STREAM_ID,
            "last_seq": last_seq,
            "cycle_id": cycle_id,
            "innings": innings,
            "next_over_no": next_over_no,
            "last_ball_at": last_ball_at,
            "interval_ms": interval_ms,
        },
    )


async def record_ops_event(
    session: AsyncSession, kind: str, *, actor: uuid.UUID | None, details: dict[str, Any]
) -> None:
    await session.execute(
        text(
            "INSERT INTO ops_events (kind, actor_user_id, details) "
            "VALUES (:kind, :actor, CAST(:details AS json))"
        ),
        {"kind": kind, "actor": actor, "details": json.dumps(details)},
    )


async def insert_outbox(session: AsyncSession, kind: str, frame: str) -> int:
    value = await session.scalar(
        text(
            "INSERT INTO outbox_events (stream_id, kind, payload) "
            "VALUES (:stream, :kind, CAST(:payload AS json)) RETURNING id"
        ),
        {"stream": STREAM_ID, "kind": kind, "payload": frame},
    )
    assert value is not None
    return int(value)


async def mark_outbox_published(session: AsyncSession, ids: list[int]) -> None:
    await session.execute(
        text("UPDATE outbox_events SET published_at = now() WHERE id = ANY(:ids)"), {"ids": ids}
    )


async def claim_stale_outbox(
    session: AsyncSession, older_than_s: float, limit: int = 50
) -> list[tuple[int, str]]:
    """Unpublished rows older than the grace period (the publisher crashed or lost the race)."""
    rows = await session.execute(
        text(
            """
            SELECT id, payload::text FROM outbox_events
            WHERE published_at IS NULL
              AND created_at < clock_timestamp() - make_interval(secs => :age)
            ORDER BY id LIMIT :limit FOR UPDATE SKIP LOCKED
            """
        ),
        {"age": older_than_s, "limit": limit},
    )
    return [(r[0], r[1]) for r in rows]


async def purge_outbox(session: AsyncSession) -> None:
    await session.execute(
        text("DELETE FROM outbox_events WHERE published_at < now() - interval '1 hour'")
    )


# ----------------------------------------------------------------------------- lease


async def acquire_lease(session: AsyncSession, owner: str, ttl_s: float) -> int | None:
    """Take the lease if it is free, expired or already ours. Returns the fencing epoch."""
    epoch = await session.scalar(
        text(
            """
            UPDATE simulator_leases SET
              epoch = CASE WHEN owner = :owner AND expires_at > clock_timestamp()
                           THEN epoch ELSE epoch + 1 END,
              acquired_at = CASE WHEN owner = :owner AND expires_at > clock_timestamp()
                                 THEN acquired_at ELSE clock_timestamp() END,
              owner = :owner,
              expires_at = clock_timestamp() + make_interval(secs => :ttl)
            WHERE stream_id = :id
              AND (owner IS NULL OR owner = :owner OR expires_at IS NULL
                   OR expires_at < clock_timestamp())
            RETURNING epoch
            """
        ),
        {"id": STREAM_ID, "owner": owner, "ttl": ttl_s},
    )
    return int(epoch) if epoch is not None else None


async def renew_lease(session: AsyncSession, owner: str, epoch: int, ttl_s: float) -> bool:
    value = await session.scalar(
        text(
            """
            UPDATE simulator_leases SET expires_at = clock_timestamp() + make_interval(secs => :ttl)
            WHERE stream_id = :id AND owner = :owner AND epoch = :epoch
              AND expires_at > clock_timestamp()
            RETURNING epoch
            """
        ),
        {"id": STREAM_ID, "owner": owner, "epoch": epoch, "ttl": ttl_s},
    )
    return value is not None


async def release_lease(session: AsyncSession, owner: str, epoch: int) -> None:
    await session.execute(
        text(
            "UPDATE simulator_leases SET expires_at = clock_timestamp() "
            "WHERE stream_id = :id AND owner = :owner AND epoch = :epoch"
        ),
        {"id": STREAM_ID, "owner": owner, "epoch": epoch},
    )


async def lease_is_valid(session: AsyncSession, owner: str, epoch: int) -> bool:
    """Fencing check, run inside the delivery transaction. FOR SHARE makes a competing
    takeover wait until this transaction ends, so no automatic delivery can commit after
    the lease has changed hands."""
    value = await session.scalar(
        text(
            """
            SELECT owner = :owner AND epoch = :epoch AND expires_at > clock_timestamp()
            FROM simulator_leases WHERE stream_id = :id FOR SHARE
            """
        ),
        {"id": STREAM_ID, "owner": owner, "epoch": epoch},
    )
    return bool(value)


async def read_lease(session: AsyncSession) -> dict[str, Any]:
    row = (
        await session.execute(
            text(
                "SELECT owner, epoch, expires_at, acquired_at, "
                "COALESCE(expires_at > clock_timestamp(), false) AS active "
                "FROM simulator_leases WHERE stream_id = :id"
            ),
            {"id": STREAM_ID},
        )
    ).first()
    if row is None:
        return {"owner": None, "epoch": 0, "active": False}
    return {
        "owner": row.owner if row.active else None,
        "epoch": row.epoch,
        "active": bool(row.active),
        "expiresAt": row.expires_at,
    }


# ----------------------------------------------------------------------------- reads


@dataclass(frozen=True, slots=True)
class SnapshotRows:
    stream: StreamRow
    cycle: CycleRow
    previous_result: dict[str, Any] | None


async def read_snapshot_rows(session: AsyncSession) -> SnapshotRows | None:
    """Stream, current cycle and previous result in ONE statement: a single MVCC snapshot, so
    `latest_seq` and the state always belong to the same committed delivery."""
    row = (
        await session.execute(
            text(
                """
                SELECT s.id, s.public_id, s.simulated, s.root_seed, s.last_seq, s.cycle_id,
                  s.innings, s.next_over_no, s.interval_ms, s.last_ball_at,
                  clock_timestamp() AS db_now,
                  EXTRACT(EPOCH FROM (clock_timestamp() - s.last_ball_at))::float8 AS age_s,
                  c.id AS c_id, c.cycle_no, c.status, c.first_seq, c.last_seq AS c_last_seq,
                  c.seed, c.state, c.result AS c_result, c.started_at,
                  (SELECT json_build_object('cycle', p.cycle_no, 'result', p.result)
                     FROM match_cycles p
                    WHERE p.stream_id = s.id AND p.status = 'completed'
                      AND p.cycle_no < c.cycle_no
                    ORDER BY p.cycle_no DESC LIMIT 1) AS previous
                FROM match_streams s JOIN match_cycles c ON c.id = s.cycle_id
                WHERE s.id = :id
                """
            ),
            {"id": STREAM_ID},
        )
    ).first()
    if row is None:
        return None
    stream = StreamRow(
        row.id,
        row.public_id,
        row.simulated,
        row.root_seed,
        row.last_seq,
        row.c_id,
        row.innings,
        row.next_over_no,
        row.interval_ms,
        row.last_ball_at,
        row.db_now,
        row.age_s,
    )
    cycle = CycleRow(
        id=row.c_id,
        cycle_no=row.cycle_no,
        status=row.status,
        first_seq=row.first_seq,
        last_seq=row.c_last_seq,
        seed=int(row.seed),
        state=_json(row.state),
        result=_json(row.c_result),
        started_at=row.started_at,
    )
    return SnapshotRows(stream, cycle, _json(row.previous))


class PgBallStore:
    """Delivery log reads for the hub and the history endpoint. Every call is its own short
    statement on a pooled connection, never a long transaction."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def max_seq(self) -> int:
        async with self._sessions() as session:
            value = await session.scalar(
                text("SELECT last_seq FROM match_streams WHERE id = :id"), {"id": STREAM_ID}
            )
        return int(value or 0)

    async def current_cycle(self) -> tuple[int, int] | None:
        """Return `(cycle_no, first_seq)` of the active cycle via one indexed PK lookup."""
        async with self._sessions() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT c.cycle_no, c.first_seq FROM match_streams s "
                        "JOIN match_cycles c ON c.id = s.cycle_id WHERE s.id = :id"
                    ),
                    {"id": STREAM_ID},
                )
            ).first()
        return (int(row[0]), int(row[1])) if row is not None else None

    async def load_tail(self, limit: int) -> list[tuple[int, str]]:
        from krikbuzz.infra.db import commentary as commentary_db

        async with self._sessions() as session:
            rows = await session.execute(
                text(
                    "SELECT seq, payload::text FROM balls WHERE stream_id = :id "
                    "ORDER BY seq DESC LIMIT :limit"
                ),
                {"id": STREAM_ID, "limit": limit},
            )
            found = [(int(r[0]), str(r[1])) for r in rows]
            found.reverse()
            return await commentary_db.hydrate_ball_rows(session, found)

    async def fetch_after(self, after: int, upto: int | None, limit: int) -> list[tuple[int, str]]:
        """Deliveries with after < seq <= upto (no upper bound when None), in order."""
        from krikbuzz.infra.db import commentary as commentary_db

        async with self._sessions() as session:
            if upto is None:
                rows = await session.execute(
                    text(
                        "SELECT seq, payload::text FROM balls WHERE stream_id = :id AND seq > :a "
                        "ORDER BY seq LIMIT :limit"
                    ),
                    {"id": STREAM_ID, "a": after, "limit": limit},
                )
            else:
                rows = await session.execute(
                    text(
                        "SELECT seq, payload::text FROM balls WHERE stream_id = :id "
                        "AND seq > :a AND seq <= :u ORDER BY seq LIMIT :limit"
                    ),
                    {"id": STREAM_ID, "a": after, "u": upto, "limit": limit},
                )
            raw = [(int(r[0]), str(r[1])) for r in rows]
            return await commentary_db.hydrate_ball_rows(session, raw)
