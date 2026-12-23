"""Migration 0004: backfill accuracy, downgrade/re-upgrade and prediction schema constraints."""

import json
import uuid

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from krikbuzz.app.live.codec import encode_state
from krikbuzz.app.live.service import LiveService
from krikbuzz.domain.cricket.deliveries import DeliveryOutcome
from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler, start_match
from krikbuzz.domain.cricket.generation import make_cycle_setup
from tests.auth.test_persistence import reset, tables_and_version
from tests.conftest import run_alembic

pytestmark = pytest.mark.db

PRED_TABLES = {"predictions", "leaderboard_totals"}


@pytest.mark.parametrize(
    ("balls_in_state", "extra_state_override", "expected_gate"),
    [
        # Mid-over (over 1 has 1 delivery attempt): over 1 locked -> next_over_no = 2
        (1, None, (1, 2)),
        # Exactly 1 over completed (6 legal balls): over 2 has 0 attempts -> next_over_no = 2
        (6, None, (1, 2)),
        # Innings 2 mid-over 4
        (0, {"innings": [{"number": 2, "over_no": 4, "over_attempts": 2, "ended": None}]}, (2, 5)),
        # Innings 2 ended all-out -> closed (21)
        (
            0,
            {"innings": [{"number": 2, "over_no": 16, "over_attempts": 3, "ended": "all_out"}]},
            (2, 21),
        ),
    ],
)
async def test_upgrade_from_0003_backfills_gate_and_preserves_data(
    migrations_database: str,
    balls_in_state: int,
    extra_state_override: dict[str, object] | None,
    expected_gate: tuple[int, int],
) -> None:
    url = migrations_database
    await reset(url)
    await run_alembic(command.upgrade, url, "0003_live_match_stream")

    setup = make_cycle_setup(1, 2026)
    state = start_match(setup).state
    if balls_in_state > 0:
        state = assign_bowler(state, setup.bowling_first.bowler_ids[0])
        for _ in range(balls_in_state):
            state = apply_delivery(state, DeliveryOutcome.hit(1)).state
    encoded = extra_state_override if extra_state_override is not None else encode_state(state)

    user_id = uuid.uuid4()
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users (id, email, name, password_hash) "
                    "VALUES (:id, 'keep@example.com', 'Keeper', 'h')"
                ),
                {"id": user_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO match_streams (id, public_id, root_seed, last_seq) "
                    "VALUES (1, 'demo', 2026, :seq)"
                ),
                {"seq": balls_in_state},
            )
            cycle_id = await conn.scalar(
                text(
                    "INSERT INTO match_cycles (stream_id, cycle_no, team_a_id, team_b_id, "
                    "toss_winner_id, toss_decision, batting_first_id, seed, first_seq, state) "
                    "VALUES (1, 1, :a, :b, :a, 'bat', :a, :seed, 1, CAST(:state AS json)) "
                    "RETURNING id"
                ),
                {
                    "a": setup.team_a.id,
                    "b": setup.team_b.id,
                    "seed": setup.seed,
                    "state": json.dumps(encoded),
                },
            )
            await conn.execute(
                text("UPDATE match_streams SET cycle_id = :cid WHERE id = 1"), {"cid": cycle_id}
            )
    finally:
        await engine.dispose()

    await run_alembic(command.upgrade, url, "head")
    names, version = await tables_and_version(url)
    assert version == "0004_predictions_and_leaderboard"
    assert names >= PRED_TABLES

    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            gate = (
                await conn.execute(
                    text("SELECT innings, next_over_no, last_seq FROM match_streams WHERE id = 1")
                )
            ).one()
            assert (gate.innings, gate.next_over_no) == expected_gate
            assert gate.last_seq == balls_in_state
            kept_user = await conn.scalar(
                text("SELECT email FROM users WHERE id = :id"), {"id": user_id}
            )
            assert kept_user == "keep@example.com"
            indexes = await conn.run_sync(
                lambda c: {i["name"] for i in inspect(c).get_indexes("predictions")}
            )
            assert {
                "ix_predictions_pending_over",
                "ix_predictions_cycle_settled",
                "ix_predictions_user_recent",
            } <= indexes
            lb_indexes = await conn.run_sync(
                lambda c: {i["name"] for i in inspect(c).get_indexes("leaderboard_totals")}
            )
            assert "ix_leaderboard_totals_rank" in lb_indexes
    finally:
        await engine.dispose()

    await run_alembic(command.downgrade, url, "0003_live_match_stream")
    names, version = await tables_and_version(url)
    assert version == "0003_live_match_stream"
    assert not (PRED_TABLES & names)

    await run_alembic(command.upgrade, url, "head")
    names, version = await tables_and_version(url)
    assert version == "0004_predictions_and_leaderboard"
    assert names >= PRED_TABLES


async def _seed_user_and_cycle(sessions: async_sessionmaker[AsyncSession]) -> tuple[uuid.UUID, int]:
    uid = uuid.uuid4()
    async with sessions() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO users (id, email, name, password_hash) "
                "VALUES (:id, :email, 'Fan', 'h')"
            ),
            {"id": uid, "email": f"{uid.hex[:8]}@example.com"},
        )
        cycle_id = await session.scalar(text("SELECT cycle_id FROM match_streams WHERE id = 1"))
    assert cycle_id is not None
    return uid, int(cycle_id)


async def test_prediction_constraints_and_uniqueness(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    uid, cycle_id = await _seed_user_and_cycle(sessions)
    base_sql = (
        "INSERT INTO predictions (stream_id, user_id, cycle_id, innings, over_no, bucket, "
        "status, truncated, actual_runs, actual_bucket, points, void_reason, settled_at) "
        "VALUES (1, :u, :c, :i, :o, :b, :s, :tr, :ar, :ab, :p, :vr, :sa)"
    )
    async with sessions() as session, session.begin():
        await session.execute(
            text(base_sql),
            {
                "u": uid, "c": cycle_id, "i": 1, "o": 5, "b": "6-10", "s": "pending",
                "tr": False, "ar": None, "ab": None, "p": None, "vr": None, "sa": None,
            },
        )  # fmt: skip

    with pytest.raises(IntegrityError, match="uq_predictions_user_cycle_innings_over"):
        async with sessions() as session, session.begin():
            await session.execute(
                text(base_sql),
                {
                    "u": uid, "c": cycle_id, "i": 1, "o": 5, "b": "11+", "s": "pending",
                    "tr": False, "ar": None, "ab": None, "p": None, "vr": None, "sa": None,
                },
            )  # fmt: skip

    bad_cases: list[tuple[dict[str, object], str]] = [
        ({"u": uuid.uuid4(), "i": 1, "o": 6, "b": "0-5"}, "predictions_user_id_fkey"),
        ({"i": 3, "o": 6, "b": "0-5"}, "ck_predictions_innings"),
        ({"i": 1, "o": 21, "b": "0-5"}, "ck_predictions_over_no"),
        ({"i": 1, "o": 6, "b": "6\u201310"}, "ck_predictions_bucket"),
        ({"i": 1, "o": 6, "b": "0-5", "s": "won"}, r"ck_predictions_(status|state)"),
        (
            {"i": 1, "o": 6, "b": "0-5", "s": "settled", "ar": 4, "ab": "0-5", "p": 5, "sa": "now"},
            "ck_predictions_points",
        ),
        (
            {"i": 1, "o": 6, "b": "0-5", "s": "pending", "p": 10},
            "ck_predictions_state",
        ),
        (
            {"i": 1, "o": 6, "b": "0-5", "s": "void", "vr": None, "sa": "now"},
            "ck_predictions_state",
        ),
        (
            {"i": 1, "o": 6, "b": "0-5", "s": "void", "vr": "rain", "sa": "now"},
            "ck_predictions_void_reason",
        ),
    ]
    for override, match in bad_cases:
        params: dict[str, object] = {
            "u": uid, "c": cycle_id, "i": 1, "o": 6, "b": "0-5", "s": "pending",
            "tr": False, "ar": None, "ab": None, "p": None, "vr": None, "sa": None,
            **override,
        }  # fmt: skip
        if params["sa"] == "now":
            sql = base_sql.replace(":sa", "clock_timestamp()")
            params.pop("sa")
        else:
            sql = base_sql
        with pytest.raises(IntegrityError, match=match):
            async with sessions() as session, session.begin():
                await session.execute(text(sql), params)

    # leaderboard_totals checks
    with pytest.raises(IntegrityError, match="ck_leaderboard_totals_exact"):
        async with sessions() as session, session.begin():
            await session.execute(
                text(
                    "INSERT INTO leaderboard_totals (stream_id, user_id, points, settled, exact) "
                    "VALUES (1, :u, 10, 1, 2)"
                ),
                {"u": uid},
            )
