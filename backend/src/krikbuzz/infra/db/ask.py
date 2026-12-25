"""Consistent read-only PostgreSQL snapshot loader for Ask the Match.

Uses a single ``REPEATABLE READ READ ONLY`` transaction so ``match_streams``,
``match_cycles``, and all full-cycle ``balls`` rows come from the exact same committed
delivery boundary. The session closes immediately before any LLM HTTP call.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from krikbuzz.app.live.codec import decode_state
from krikbuzz.domain.ask.facts import BallFactRow, MatchSnapshot
from krikbuzz.domain.cricket.generation import make_cycle_setup
from krikbuzz.infra.db import live


async def load_ask_snapshot(session: AsyncSession, *, match_id: str) -> MatchSnapshot | None:
    """Capture one immutable, full-cycle snapshot. Returns ``None`` if stream is absent."""
    if match_id != live.PUBLIC_ID:
        return None

    async with session.begin():
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        rows = await live.read_snapshot_rows(session)
        if rows is None:
            return None
        stream, cycle = rows.stream, rows.cycle
        as_of_seq = int(stream.last_seq)

        ball_rows = await session.execute(
            text(
                """
                SELECT seq, innings, over_no, is_legal, runs_bat, extra_type, extra_runs,
                       total_runs, boundary, wicket_kind, player_out_id, batter_id,
                       non_striker_id, bowler_id, score_runs, score_wickets,
                       COALESCE(payload->>'label', '') AS label
                FROM balls
                WHERE stream_id = :sid
                  AND cycle_id = :cid
                  AND seq <= :as_of
                ORDER BY seq ASC
                """
            ),
            {"sid": live.STREAM_ID, "cid": cycle.id, "as_of": as_of_seq},
        )
        balls = tuple(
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
            for r in ball_rows
        )

    setup = make_cycle_setup(cycle.cycle_no, stream.root_seed)
    state = decode_state(cycle.state, setup)
    last_label = balls[-1].label if balls else None
    return MatchSnapshot(
        match_id=stream.public_id,
        cycle_no=cycle.cycle_no,
        cycle_first_seq=cycle.first_seq,
        as_of_seq=as_of_seq,
        last_ball_label=last_label,
        state=state,
        balls=balls,
    )
