"""Migration 0003: upgrade, downgrade, re-upgrade and the constraints that protect the log."""

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.service import LiveService
from tests.auth.test_persistence import reset, tables_and_version
from tests.conftest import run_alembic

pytestmark = pytest.mark.db

LIVE = {
    "match_streams", "simulator_leases", "match_cycles", "balls",
    "ball_commentary", "outbox_events", "ops_events",
}  # fmt: skip


async def test_upgrade_downgrade_and_reupgrade_keep_earlier_tables(
    migrations_database: str,
) -> None:
    url = migrations_database
    await reset(url)
    await run_alembic(command.upgrade, url, "0002_users_and_rate_counters")
    names, version = await tables_and_version(url)
    assert version == "0002_users_and_rate_counters" and not LIVE & names

    await run_alembic(command.upgrade, url, "head")  # an existing database moves forward
    names, version = await tables_and_version(url)
    assert version == "0004_predictions_and_leaderboard" and names >= LIVE

    await run_alembic(command.downgrade, url, "0002_users_and_rate_counters")
    names, version = await tables_and_version(url)
    assert version == "0002_users_and_rate_counters"
    assert not LIVE & names and {"users", "rate_counters"} <= names

    await run_alembic(command.upgrade, url, "head")
    names, _ = await tables_and_version(url)
    assert names >= LIVE


async def execute(sessions: async_sessionmaker[AsyncSession], sql: str) -> None:
    async with sessions() as session, session.begin():
        await session.execute(text(sql))


async def test_public_match_identity_is_unique(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    with pytest.raises(Exception, match="uq_match_streams_public_id"):
        await execute(
            sessions, "INSERT INTO match_streams (id, public_id, root_seed) VALUES (2, 'demo', 1)"
        )
    with pytest.raises(Exception, match="ck_match_streams_public_id"):
        await execute(
            sessions,
            "INSERT INTO match_streams (id, public_id, root_seed) VALUES (3, 'Bad Id!', 1)",
        )


async def test_cycle_identity_is_unique_per_stream(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    with pytest.raises(Exception, match="uq_match_cycles_stream_cycle"):
        await execute(
            sessions,
            "INSERT INTO match_cycles (stream_id, cycle_no, team_a_id, team_b_id, toss_winner_id, "
            "toss_decision, batting_first_id, seed, first_seq, state, status, ended_at) "
            "VALUES (1, 1, 'a', 'b', 'a', 'bat', 'a', 1, 1, '{}', 'abandoned', now())",
        )


@pytest.mark.parametrize(
    ("change", "constraint"),
    [
        ("total_runs = 9", "ck_balls_runs"),
        ("is_legal = NOT is_legal", "ck_balls_legal"),
        ("innings = 3", "ck_balls_innings"),
        ("over_no = 21", "ck_balls_over"),
        ("wicket_kind = 'bowled'", "ck_balls_wicket"),
        ("innings_end = 'weather'", "ck_balls_innings_end"),
        ("seq = 0", "ck_balls_seq"),
    ],
)
async def test_database_refuses_inconsistent_deliveries(
    sessions: async_sessionmaker[AsyncSession], service: LiveService, change: str, constraint: str
) -> None:
    await service.tick()
    with pytest.raises(Exception, match=constraint):
        async with sessions() as session, session.begin():
            await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            await session.execute(text(f"UPDATE balls SET {change} WHERE seq = 1"))  # noqa: S608


async def test_every_delivery_gets_a_commentary_job_for_phase_nine(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    for _ in range(5):
        await service.tick()
    async with sessions() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT seq, status FROM ball_commentary WHERE status = 'pending' ORDER BY seq"
                )
            )
        ).all()
    assert [r[0] for r in rows] == [1, 2, 3, 4, 5]  # recoverable by the partial index on status
    with pytest.raises(Exception, match="fk_ball_commentary_ball"):
        await execute(
            sessions, "INSERT INTO ball_commentary (stream_id, seq, cycle_id) VALUES (1, 99, 1)"
        )
