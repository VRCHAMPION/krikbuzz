"""The authoritative delivery transaction against PostgreSQL."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.service import DeliveryContext, LeadershipLost, LiveService, TickResult
from krikbuzz.domain.cricket.engine import start_match
from krikbuzz.domain.cricket.generation import make_cycle_setup, simulate_step
from tests.live.conftest import make_service

pytestmark = pytest.mark.db


async def rows(sessions: async_sessionmaker[AsyncSession], sql: str, **params: object):  # type: ignore[no-untyped-def]
    async with sessions() as session:
        return (await session.execute(text(sql), params)).all()


async def scalar(sessions: async_sessionmaker[AsyncSession], sql: str, **params: object) -> object:
    async with sessions() as session:
        return await session.scalar(text(sql), params)


# ------------------------------------------------------------------ initialisation


async def test_fresh_database_gets_a_playable_demo_match(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    svc = make_service(sessions)
    await svc.initialize()
    stream = (
        await rows(sessions, "SELECT public_id, last_seq, cycle_id, interval_ms FROM match_streams")
    )[0]
    assert (stream.public_id, stream.last_seq, stream.interval_ms) == ("demo", 0, 2800)
    cycle = (await rows(sessions, "SELECT cycle_no, status, first_seq FROM match_cycles"))[0]
    assert (cycle.cycle_no, cycle.status, cycle.first_seq) == (1, "live", 1)
    first = await svc.tick()
    assert first.seq == 1


async def test_initialisation_is_idempotent_and_concurrency_safe(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    services = [make_service(sessions, f"t:{n}:x") for n in range(6)]
    await asyncio.gather(*(s.initialize() for s in services))
    await services[0].initialize()
    assert await scalar(sessions, "SELECT count(*) FROM match_streams") == 1
    assert await scalar(sessions, "SELECT count(*) FROM match_cycles") == 1
    assert await scalar(sessions, "SELECT count(*) FROM simulator_leases") == 1


async def test_restart_resumes_the_persisted_match(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    for _ in range(7):
        await service.tick()
    reborn = make_service(sessions, "t:2:restarted")
    await reborn.initialize()  # a restart re-runs initialisation: must change nothing
    assert await scalar(sessions, "SELECT last_seq FROM match_streams") == 7
    assert (await reborn.tick()).seq == 8


# ------------------------------------------------------------- delivery transaction


async def test_sequence_is_contiguous_across_innings_and_cycles(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    results: list[TickResult] = []
    while not results or results[-1].cycle_no == 1:
        results.append(await service.tick())
        assert len(results) < 700
    for _ in range(5):  # a few balls into cycle 2
        results.append(await service.tick())

    assert [r.seq for r in results] == list(range(1, len(results) + 1))
    balls = await rows(
        sessions,
        "SELECT seq, cycle_id, innings, over_no, ball_in_over, legal_in_over, is_legal, "
        "innings_end, ends_cycle FROM balls ORDER BY seq",
    )
    assert [b.seq for b in balls] == list(range(1, len(balls) + 1))
    # the public sequence did not reset when the cycle changed
    cycles = await rows(
        sessions, "SELECT cycle_no, status, first_seq, last_seq FROM match_cycles ORDER BY cycle_no"
    )
    assert [c.status for c in cycles] == ["completed", "live"]
    assert cycles[0].first_seq == 1
    assert cycles[1].first_seq == cycles[0].last_seq + 1
    assert balls[cycles[0].last_seq - 1].ends_cycle is True
    assert sum(1 for b in balls if b.ends_cycle) == 1
    assert {b.innings for b in balls if b.seq <= cycles[0].last_seq} == {1, 2}
    # overs advance only after six legal balls; wides and no-balls do not count
    by_over: dict[tuple[int, int], int] = {}
    for b in balls:
        if b.seq <= cycles[0].last_seq and b.is_legal:
            by_over[(b.innings, b.over_no)] = by_over.get((b.innings, b.over_no), 0) + 1
    assert all(count <= 6 for count in by_over.values())
    assert max(by_over.values()) == 6
    assert await scalar(
        sessions, "SELECT count(*) FROM ball_commentary WHERE status = 'pending'"
    ) == len(balls)


async def test_stored_delivery_is_the_real_engine_result(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    """Replaying the seed in memory must give exactly the stored deliveries."""
    setup = make_cycle_setup(1, 2026)
    state = start_match(setup).state
    for seq in range(1, 61):
        expected = simulate_step(state)
        state = expected.state
        got = await service.tick()
        payload = json.loads(got.payload_text)
        delivery = expected.delivery
        assert delivery is not None
        assert payload["seq"] == seq
        assert payload["label"] == delivery.label
        assert payload["scoreAfter"]["runs"] == delivery.runs_after
        assert payload["batter"]["id"] == delivery.striker_id
        assert payload["bowler"]["id"] == delivery.bowler_id
        assert payload["totalRuns"] == delivery.total_runs


async def test_state_survives_restart_exactly(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    """Restarting (a cold service with no cache) after every few balls must not change a
    single delivery compared with an uninterrupted in-memory run."""
    setup = make_cycle_setup(1, 2026)
    state = start_match(setup).state
    expected_labels = []
    for _ in range(300):
        step = simulate_step(state)
        state = step.state
        expected_labels.append((step.delivery.label, step.delivery.runs_after))  # type: ignore[union-attr]
        if state.status.value == "completed":
            break
    got = []
    for n in range(1, len(expected_labels) + 1):
        svc = (
            service if n % 7 else make_service(sessions, f"t:{n}:fresh")
        )  # cold restart now and then
        payload = json.loads((await svc.tick()).payload_text)
        got.append((payload["label"], payload["scoreAfter"]["runs"]))
    assert got == expected_labels


async def test_rollback_leaves_no_trace_and_the_next_delivery_reuses_the_seq(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    await service.tick()
    await service.tick()

    async def failing_hook(ctx: DeliveryContext) -> None:
        raise RuntimeError("boom after the insert")

    service.delivery_hooks.append(failing_hook)
    with pytest.raises(RuntimeError):
        await service.tick()
    assert await scalar(sessions, "SELECT count(*) FROM balls") == 2
    assert await scalar(sessions, "SELECT last_seq FROM match_streams") == 2
    assert await scalar(sessions, "SELECT count(*) FROM ball_commentary") == 2
    service.delivery_hooks.clear()
    again = await service.tick()
    assert again.seq == 3  # no gap, no reuse of a committed number
    assert await scalar(sessions, "SELECT count(*) FROM balls") == 3


async def test_hooks_run_inside_the_transaction(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    seen: list[tuple[int, bool, str]] = []

    async def hook(ctx: DeliveryContext) -> None:
        # the delivery is visible to this transaction but not yet to anyone else
        inside = await ctx.tx.scalar(
            text("SELECT count(*) FROM balls WHERE seq = :s"), {"s": ctx.seq}
        )
        outside = await scalar(sessions, "SELECT count(*) FROM balls WHERE seq = :s", s=ctx.seq)
        seen.append((int(inside or 0), outside == 0, ctx.mode))

    service.delivery_hooks.append(hook)
    await service.tick()
    assert seen == [(1, True, "manual")]


async def test_concurrent_manual_ticks_never_duplicate_a_sequence_number(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    others = [make_service(sessions, f"t:{n}:c") for n in range(4)]
    results = await asyncio.gather(*(s.tick() for s in [service, *others] * 3))
    assert sorted(r.seq for r in results) == list(range(1, 16))
    assert await scalar(sessions, "SELECT count(*) FROM balls") == 15
    assert await scalar(sessions, "SELECT count(DISTINCT seq) FROM balls") == 15


async def test_database_rejects_a_duplicate_sequence_number(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    await service.tick()
    with pytest.raises(Exception, match=r"pk_balls|duplicate"):
        async with sessions() as session, session.begin():
            await session.execute(text("INSERT INTO balls SELECT * FROM balls WHERE seq = 1"))


# ----------------------------------------------------------------------- lease


async def test_only_one_instance_holds_the_lease(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    a, b = make_service(sessions, "a:1:a"), make_service(sessions, "b:2:b")
    await a.initialize()
    lease_a = await a.acquire_lease()
    assert lease_a is not None and lease_a.epoch == 1
    assert await b.acquire_lease() is None
    assert await a.renew_lease(lease_a)
    again = await a.acquire_lease()  # re-acquiring our own live lease keeps the epoch
    assert again == lease_a


async def test_many_contenders_elect_exactly_one_leader(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    services = [make_service(sessions, f"n{n}:1:x") for n in range(8)]
    await services[0].initialize()
    leases = await asyncio.gather(*(s.acquire_lease() for s in services))
    assert sum(lease is not None for lease in leases) == 1


async def test_expired_lease_is_taken_over_and_the_old_leader_is_fenced_out(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    a = make_service(sessions, "a:1:a", lease_ttl_s=0.3)
    b = make_service(sessions, "b:2:b", lease_ttl_s=0.3)
    await a.initialize()
    old = await a.acquire_lease()
    assert old is not None
    await a.tick(lease=old)  # fine while the lease is valid
    await asyncio.sleep(0.5)  # a pauses (long GC, network partition) past the expiry
    new = await b.acquire_lease()
    assert new is not None and new.epoch == old.epoch + 1
    with pytest.raises(LeadershipLost):  # the fencing check inside the transaction
        await a.tick(lease=old)
    assert not await a.renew_lease(old)
    assert await scalar(sessions, "SELECT count(*) FROM balls") == 1  # nothing committed by a
    await b.tick(lease=new)
    assert await scalar(sessions, "SELECT count(*) FROM balls") == 2


async def test_expired_lease_without_a_new_owner_is_also_fenced(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    a = make_service(sessions, "a:1:a", lease_ttl_s=0.3)
    await a.initialize()
    lease = await a.acquire_lease()
    assert lease is not None
    await asyncio.sleep(0.5)
    with pytest.raises(LeadershipLost):
        await a.tick(lease=lease)


async def test_released_lease_can_be_taken_immediately(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    a, b = make_service(sessions, "a:1:a"), make_service(sessions, "b:2:b")
    await a.initialize()
    lease = await a.acquire_lease()
    assert lease is not None
    await a.release_lease(lease)
    taken = await b.acquire_lease()
    assert taken is not None and taken.epoch == lease.epoch + 1


async def test_takeover_waits_for_an_in_flight_delivery(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """FOR SHARE on the lease row: a competing takeover cannot slip in while a fenced delivery
    is still open, so no automatic delivery can commit after the lease changed hands."""
    a = make_service(sessions, "a:1:a", lease_ttl_s=0.4)
    b = make_service(sessions, "b:2:b", lease_ttl_s=0.4)
    await a.initialize()
    lease = await a.acquire_lease()
    assert lease is not None
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_hook(ctx: DeliveryContext) -> None:
        entered.set()
        await release.wait()

    a.delivery_hooks.append(slow_hook)
    ticking = asyncio.create_task(a.tick(lease=lease))
    await entered.wait()
    await asyncio.sleep(0.6)  # the lease expires while the transaction is still open
    takeover = asyncio.create_task(b.acquire_lease())
    await asyncio.sleep(0.2)
    assert not takeover.done()  # blocked behind the open delivery
    release.set()
    assert (await ticking).seq == 1
    new = await takeover
    assert new is not None and new.epoch == lease.epoch + 1


# ----------------------------------------------------------- administrative changes


async def test_new_match_abandons_the_cycle_and_keeps_history_and_sequence(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    for _ in range(10):
        await service.tick()
    actor = None
    change = await service.new_match(actor=actor)
    assert change.cycle_no == 2
    cycles = await rows(
        sessions, "SELECT cycle_no, status, first_seq, last_seq FROM match_cycles ORDER BY cycle_no"
    )
    assert [(c.cycle_no, c.status, c.first_seq, c.last_seq) for c in cycles] == [
        (1, "abandoned", 1, 10),
        (2, "live", 11, None),
    ]
    assert await scalar(sessions, "SELECT count(*) FROM balls") == 10  # history untouched
    assert await scalar(sessions, "SELECT last_seq FROM match_streams") == 10
    nxt = await service.tick()
    assert nxt.seq == 11 and nxt.cycle_no == 2
    assert await scalar(sessions, "SELECT count(*) FROM outbox_events") == 2
    assert await scalar(sessions, "SELECT count(*) FROM ops_events WHERE kind = 'new_match'") == 1


async def test_new_match_before_any_delivery_and_repeated_commands(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    await service.new_match(actor=None)
    await service.new_match(actor=None)
    cycles = await rows(
        sessions, "SELECT cycle_no, status, first_seq, last_seq FROM match_cycles ORDER BY cycle_no"
    )
    assert [(c.cycle_no, c.status, c.last_seq) for c in cycles] == [
        (1, "abandoned", None),
        (2, "abandoned", None),
        (3, "live", None),
    ]
    assert (await service.tick()).seq == 1


async def test_exactly_one_live_cycle_is_enforced_by_the_database(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    with pytest.raises(Exception, match="uq_match_cycles_one_live"):
        async with sessions() as session, session.begin():
            await session.execute(
                text(
                    "INSERT INTO match_cycles (stream_id, cycle_no, team_a_id, team_b_id, "
                    "toss_winner_id, toss_decision, batting_first_id, seed, first_seq, state) "
                    "VALUES (1, 99, 'a', 'b', 'a', 'bat', 'a', 1, 1, '{}')"
                )
            )


async def test_set_interval_is_bounded(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    await service.set_interval(1500, actor=None)
    assert await scalar(sessions, "SELECT interval_ms FROM match_streams") == 1500
    with pytest.raises(Exception, match="ck_match_streams_interval"):
        await service.set_interval(3500, actor=None)


async def test_manual_step_is_audited(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    await service.tick(actor=None)
    assert await scalar(sessions, "SELECT count(*) FROM ops_events WHERE kind = 'admin_step'") == 1


# --------------------------------------------------------------------- snapshot


async def test_snapshot_matches_the_committed_stream(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    last = None
    for _ in range(40):
        last = await service.tick()
    assert last is not None
    snap = await service.snapshot()
    payload = json.loads(last.payload_text)
    assert snap["latestSeq"] == 40 == payload["seq"]
    board = snap["scoreboard"]
    assert (board["runs"], board["wickets"]) == (
        payload["scoreAfter"]["runs"],
        payload["scoreAfter"]["wickets"],
    )
    assert board["overs"] == payload["scoreAfter"]["overs"]
    assert board["striker"]["id"] == payload["crease"]["striker"]["id"]
    assert snap["cycleStartSeq"] == 1
    assert snap["recent"][-1]["seq"] == 40 and len(snap["recent"]) == 12
    assert snap["simulated"] is True and snap["matchId"] == "demo"
    card = snap["scorecard"]["innings"][0]
    assert sum(r["runs"] for r in card["batting"]) + card["extras"]["total"] == card["runs"]
    assert sum(o["runs"] for o in card["overByOver"]) == card["runs"]
    assert sum(o["wickets"] for o in card["overByOver"]) == card["wickets"]


async def test_snapshot_is_consistent_while_deliveries_commit(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    stop = asyncio.Event()

    async def writer() -> None:
        while not stop.is_set():
            await service.tick()

    task = asyncio.create_task(writer())
    try:
        for _ in range(25):
            snap = await service.snapshot()
            runs_by_seq = await scalar(
                sessions, "SELECT score_runs FROM balls WHERE seq = :s", s=snap["latestSeq"]
            )
            if snap["latestSeq"] and snap["scoreboard"]["innings"] == snap["recent"][-1]["innings"]:
                assert snap["scoreboard"]["runs"] == runs_by_seq
            await asyncio.sleep(0.01)
    finally:
        stop.set()
        await task


async def test_freshness_and_status(
    sessions: async_sessionmaker[AsyncSession], service: LiveService
) -> None:
    empty = await service.freshness()
    assert empty["latestSeq"] == 0 and empty["ageMs"] is None
    await service.tick()
    fresh = await service.freshness()
    assert fresh["latestSeq"] == 1 and 0 <= fresh["ageMs"] < 5000
    status = await service.admin_status()
    assert status["cycle"] == 1 and status["latestSeq"] == 1 and status["leader"] is None
    assert isinstance(fresh["serverTime"], datetime)
    assert fresh["serverTime"] - timedelta(seconds=5) < datetime.now(UTC)
    assert uuid.UUID(int=0)  # keeps the import honest for later phases
