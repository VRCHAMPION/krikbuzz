"""PostgreSQL repository for match intelligence history loading and G2 summary jobs."""

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from krikbuzz.app.live.codec import decode_state
from krikbuzz.domain.ask.facts import BallFactRow
from krikbuzz.domain.cricket.generation import make_cycle_setup
from krikbuzz.domain.cricket.state import MatchState
from krikbuzz.infra.db import live

CLAIM_EXPIRE_S = 30.0


@dataclass(frozen=True, slots=True)
class LoadedCycle:
    cycle_id: int
    cycle_no: int
    status: str
    first_seq: int
    last_seq: int | None
    as_of_seq: int
    state: MatchState
    balls: tuple[BallFactRow, ...]
    previous_result: dict[str, Any] | None
    result: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class ClaimedSummaryJob:
    cycle_id: int
    cycle_no: int
    summary_type: str
    innings: int
    source_seq: int
    attempts: int
    claim_token: uuid.UUID
    facts_bundle: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StoredSummary:
    cycle_id: int
    cycle_no: int
    summary_type: str
    innings: int
    status: str
    source_seq: int
    headline: str | None
    summary_text: str | None
    facts: dict[str, Any]
    highlights: list[dict[str, str]] | None
    provider: str | None
    model: str | None
    validation_status: str | None
    created_at: datetime
    ready_at: datetime | None


def _parse_json(val: Any) -> Any:
    return json.loads(val) if isinstance(val, str) else val


async def fetch_cycle_balls(
    session: AsyncSession,
    *,
    cycle_id: int,
    upto_seq: int | None = None,
) -> tuple[BallFactRow, ...]:
    if upto_seq is not None:
        rows = await session.execute(
            text(
                """
                SELECT seq, innings, over_no, is_legal, runs_bat, extra_type, extra_runs,
                       total_runs, boundary, wicket_kind, player_out_id, batter_id,
                       non_striker_id, bowler_id, score_runs, score_wickets,
                       COALESCE(payload->>'label', '') AS label
                FROM balls
                WHERE stream_id = :sid AND cycle_id = :cid AND seq <= :upto
                ORDER BY seq ASC
                """
            ),
            {"sid": live.STREAM_ID, "cid": cycle_id, "upto": upto_seq},
        )
    else:
        rows = await session.execute(
            text(
                """
                SELECT seq, innings, over_no, is_legal, runs_bat, extra_type, extra_runs,
                       total_runs, boundary, wicket_kind, player_out_id, batter_id,
                       non_striker_id, bowler_id, score_runs, score_wickets,
                       COALESCE(payload->>'label', '') AS label
                FROM balls
                WHERE stream_id = :sid AND cycle_id = :cid
                ORDER BY seq ASC
                """
            ),
            {"sid": live.STREAM_ID, "cid": cycle_id},
        )
    return tuple(
        BallFactRow(
            seq=int(r.seq),
            innings=int(r.innings),
            over_no=int(r.over_no),
            is_legal=bool(r.is_legal),
            runs_bat=int(r.runs_bat),
            extra_type=str(r.extra_type),
            extra_runs=int(r.extra_runs),
            total_runs=int(r.total_runs),
            boundary=int(r.boundary) if r.boundary is not None else None,
            wicket_kind=str(r.wicket_kind) if r.wicket_kind is not None else None,
            player_out_id=str(r.player_out_id) if r.player_out_id is not None else None,
            batter_id=str(r.batter_id),
            non_striker_id=str(r.non_striker_id),
            bowler_id=str(r.bowler_id),
            score_runs=int(r.score_runs),
            score_wickets=int(r.score_wickets),
            label=str(r.label),
        )
        for r in rows
    )


async def load_cycle_snapshot(
    session: AsyncSession, *, cycle_no: int | None = None
) -> LoadedCycle | None:
    """Load one authoritative cycle (active when `cycle_no` is None) in REPEATABLE READ."""
    async with session.begin():
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        if cycle_no is None:
            rows = await live.read_snapshot_rows(session)
            if rows is None:
                return None
            stream, cycle, prev = rows.stream, rows.cycle, rows.previous_result
            as_of = int(stream.last_seq)
            root_seed = stream.root_seed
        else:
            srow = (
                await session.execute(
                    text("SELECT root_seed, last_seq FROM match_streams WHERE id = :sid"),
                    {"sid": live.STREAM_ID},
                )
            ).first()
            if srow is None:
                return None
            root_seed = int(srow.root_seed)
            crow = (
                await session.execute(
                    text(
                        """
                        SELECT id, cycle_no, status, first_seq, last_seq, seed, state, result,
                               started_at,
                               (SELECT json_build_object('cycle', p.cycle_no, 'result', p.result)
                                  FROM match_cycles p
                                 WHERE p.stream_id = :sid AND p.status = 'completed'
                                   AND p.cycle_no < c.cycle_no
                                 ORDER BY p.cycle_no DESC LIMIT 1) AS previous
                        FROM match_cycles c
                        WHERE c.stream_id = :sid AND c.cycle_no = :cno
                        """
                    ),
                    {"sid": live.STREAM_ID, "cno": cycle_no},
                )
            ).first()
            if crow is None:
                return None
            cycle = live.CycleRow(
                id=int(crow.id),
                cycle_no=int(crow.cycle_no),
                status=str(crow.status),
                first_seq=int(crow.first_seq),
                last_seq=int(crow.last_seq) if crow.last_seq is not None else None,
                seed=int(crow.seed),
                state=_parse_json(crow.state),
                result=_parse_json(crow.result),
                started_at=crow.started_at,
            )
            prev = _parse_json(crow.previous)
            as_of = cycle.last_seq if cycle.last_seq is not None else int(srow.last_seq)

        balls = await fetch_cycle_balls(session, cycle_id=cycle.id, upto_seq=as_of)

    setup = make_cycle_setup(cycle.cycle_no, root_seed)
    state = decode_state(cycle.state, setup)
    return LoadedCycle(
        cycle_id=cycle.id,
        cycle_no=cycle.cycle_no,
        status=cycle.status,
        first_seq=cycle.first_seq,
        last_seq=cycle.last_seq,
        as_of_seq=balls[-1].seq if balls else as_of,
        state=state,
        balls=balls,
        previous_result=prev,
        result=cycle.result,
    )


async def insert_summary_job(
    session: AsyncSession,
    *,
    cycle_id: int,
    summary_type: str,
    innings: int,
    source_seq: int,
    facts_bundle: dict[str, Any],
) -> None:
    """Idempotently enqueue a G2 innings or completed-match summary job inside a tx."""
    await session.execute(
        text(
            """
            INSERT INTO innings_summaries (cycle_id, summary_type, innings, source_seq, facts)
            VALUES (:cid, :stype, :inn, :seq, CAST(:facts AS jsonb))
            ON CONFLICT (cycle_id, summary_type, innings) DO NOTHING
            """
        ),
        {
            "cid": cycle_id,
            "stype": summary_type,
            "inn": innings,
            "seq": source_seq,
            "facts": json.dumps(facts_bundle, separators=(",", ":"), ensure_ascii=False),
        },
    )


async def claim_summary_jobs(session: AsyncSession, *, limit: int = 2) -> list[ClaimedSummaryJob]:
    token = uuid.uuid4()
    rows = (
        await session.execute(
            text(
                """
                WITH picked AS (
                  SELECT cycle_id, summary_type, innings
                  FROM innings_summaries
                  WHERE (
                    (status = 'pending' AND next_attempt_at <= clock_timestamp())
                    OR (status = 'in_progress'
                        AND claimed_at < clock_timestamp() - make_interval(secs => :expire_s))
                  )
                  ORDER BY next_attempt_at ASC, cycle_id DESC, innings DESC
                  LIMIT :lim
                  FOR UPDATE SKIP LOCKED
                ),
                upd AS (
                  UPDATE innings_summaries s
                  SET status = 'in_progress',
                      attempts = s.attempts + 1,
                      claim_token = :tok,
                      claimed_at = clock_timestamp()
                  FROM picked p
                  WHERE s.cycle_id = p.cycle_id
                    AND s.summary_type = p.summary_type
                    AND s.innings = p.innings
                  RETURNING s.cycle_id, s.summary_type, s.innings, s.source_seq,
                            s.attempts, s.claim_token, s.facts
                )
                SELECT u.cycle_id, mc.cycle_no, u.summary_type, u.innings, u.source_seq,
                       u.attempts, u.claim_token, u.facts
                FROM upd u
                JOIN match_cycles mc ON mc.id = u.cycle_id
                """
            ),
            {"expire_s": CLAIM_EXPIRE_S, "lim": max(1, limit), "tok": token},
        )
    ).all()
    return [
        ClaimedSummaryJob(
            cycle_id=int(r.cycle_id),
            cycle_no=int(r.cycle_no),
            summary_type=str(r.summary_type),
            innings=int(r.innings),
            source_seq=int(r.source_seq),
            attempts=int(r.attempts),
            claim_token=r.claim_token,
            facts_bundle=_parse_json(r.facts),
        )
        for r in rows
    ]


async def finalize_summary(
    session: AsyncSession,
    *,
    cycle_id: int,
    summary_type: str,
    innings: int,
    claim_token: uuid.UUID,
    status: str,
    headline: str,
    summary_text: str,
    highlights: list[dict[str, str]],
    provider: str,
    model: str,
    validation_status: str,
    outbox_frame: str,
) -> int | None:
    """Persist validated AI or honest deterministic fallback iff claim_token matches."""
    updated = await session.scalar(
        text(
            """
            UPDATE innings_summaries
            SET status = :st,
                headline = :hl,
                summary_text = :txt,
                highlights = CAST(:hls AS jsonb),
                provider = :prov,
                model = :mdl,
                validation_status = :vstat,
                last_error = NULL,
                claim_token = NULL,
                claimed_at = NULL,
                ready_at = clock_timestamp()
            WHERE cycle_id = :cid
              AND summary_type = :stype
              AND innings = :inn
              AND status = 'in_progress'
              AND claim_token = :tok
            RETURNING cycle_id
            """
        ),
        {
            "cid": cycle_id,
            "stype": summary_type,
            "inn": innings,
            "tok": claim_token,
            "st": status,
            "hl": headline,
            "txt": summary_text,
            "hls": json.dumps(highlights, separators=(",", ":"), ensure_ascii=False),
            "prov": provider,
            "mdl": model,
            "vstat": validation_status,
        },
    )
    if updated is None:
        return None
    return await live.insert_outbox(session, "innings_summary", outbox_frame)


async def delay_summary(
    session: AsyncSession,
    *,
    cycle_id: int,
    summary_type: str,
    innings: int,
    claim_token: uuid.UUID,
    error_code: str,
    backoff_s: float,
) -> bool:
    updated = await session.scalar(
        text(
            """
            UPDATE innings_summaries
            SET status = 'pending',
                last_error = :err,
                claim_token = NULL,
                claimed_at = NULL,
                next_attempt_at = clock_timestamp() + make_interval(secs => :b)
            WHERE cycle_id = :cid
              AND summary_type = :stype
              AND innings = :inn
              AND status = 'in_progress'
              AND claim_token = :tok
            RETURNING cycle_id
            """
        ),
        {
            "cid": cycle_id,
            "stype": summary_type,
            "inn": innings,
            "tok": claim_token,
            "err": error_code[:120],
            "b": max(1.0, backoff_s),
        },
    )
    return updated is not None


def _to_stored(r: Any) -> StoredSummary:
    return StoredSummary(
        cycle_id=int(r.cycle_id),
        cycle_no=int(r.cycle_no),
        summary_type=str(r.summary_type),
        innings=int(r.innings),
        status=str(r.status),
        source_seq=int(r.source_seq),
        headline=r.headline,
        summary_text=r.summary_text,
        facts=_parse_json(r.facts),
        highlights=_parse_json(r.highlights) if r.highlights is not None else None,
        provider=r.provider,
        model=r.model,
        validation_status=r.validation_status,
        created_at=r.created_at,
        ready_at=r.ready_at,
    )


async def get_summary(
    session: AsyncSession,
    *,
    cycle_no: int,
    summary_type: str,
    innings: int,
) -> StoredSummary | None:
    row = (
        await session.execute(
            text(
                """
                SELECT s.cycle_id, mc.cycle_no, s.summary_type, s.innings, s.status,
                       s.source_seq, s.headline, s.summary_text, s.facts, s.highlights,
                       s.provider, s.model, s.validation_status, s.created_at, s.ready_at
                FROM innings_summaries s
                JOIN match_cycles mc ON mc.id = s.cycle_id
                WHERE mc.stream_id = :sid
                  AND mc.cycle_no = :cno
                  AND s.summary_type = :stype
                  AND s.innings = :inn
                """
            ),
            {"sid": live.STREAM_ID, "cno": cycle_no, "stype": summary_type, "inn": innings},
        )
    ).first()
    return _to_stored(row) if row is not None else None


async def list_recent_completed_summaries(
    session: AsyncSession, *, limit: int = 10
) -> list[StoredSummary]:
    rows = (
        await session.execute(
            text(
                """
                SELECT s.cycle_id, mc.cycle_no, s.summary_type, s.innings, s.status,
                       s.source_seq, s.headline, s.summary_text, s.facts, s.highlights,
                       s.provider, s.model, s.validation_status, s.created_at, s.ready_at
                FROM innings_summaries s
                JOIN match_cycles mc ON mc.id = s.cycle_id
                WHERE mc.stream_id = :sid
                  AND s.summary_type = 'match'
                  AND mc.status = 'completed'
                ORDER BY mc.cycle_no DESC
                LIMIT :lim
                """
            ),
            {"sid": live.STREAM_ID, "lim": max(1, min(limit, 30))},
        )
    ).all()
    return [_to_stored(r) for r in rows]


async def list_cycle_summaries(session: AsyncSession, *, cycle_no: int) -> list[StoredSummary]:
    rows = (
        await session.execute(
            text(
                """
                SELECT s.cycle_id, mc.cycle_no, s.summary_type, s.innings, s.status,
                       s.source_seq, s.headline, s.summary_text, s.facts, s.highlights,
                       s.provider, s.model, s.validation_status, s.created_at, s.ready_at
                FROM innings_summaries s
                JOIN match_cycles mc ON mc.id = s.cycle_id
                WHERE mc.stream_id = :sid AND mc.cycle_no = :cno
                ORDER BY s.summary_type ASC, s.innings ASC
                """
            ),
            {"sid": live.STREAM_ID, "cno": cycle_no},
        )
    ).all()
    return [_to_stored(r) for r in rows]
