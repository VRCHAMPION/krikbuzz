"""The automatic simulator: scheduling, single-writer election, failover and recovery."""

import asyncio
import itertools
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.live.runtime import LiveRuntime
from krikbuzz.app.live.service import LiveService, TickResult
from tests.conftest import make_settings
from tests.live.conftest import make_service

pytestmark = pytest.mark.db

Sessions = async_sessionmaker[AsyncSession]


def runtime_settings(database_url: str, **overrides: object) -> Any:
    return make_settings(
        database_url=database_url,
        live_enabled=True,
        simulator_enabled=True,
        lease_ttl_s=1.0,
        lease_renew_s=0.2,
        tail_poll_ms=250,
        ws_heartbeat_s=1.0,
        **overrides,
    )


@pytest_asyncio.fixture
async def fast_stream(sessions: Sessions) -> Sessions:
    """A demo stream whose interval is the 500 ms minimum, so tests stay short."""
    service = make_service(sessions)
    await service.initialize()
    await service.set_interval(500, actor=None)
    return sessions


async def start_runtime(
    sessions: Sessions, database_url: str, name: str, **overrides: object
) -> LiveRuntime:
    runtime = LiveRuntime(
        sessions, runtime_settings(database_url, **overrides), instance_id=f"{name}:1:{name}"
    )
    runtime.start()
    async with asyncio.timeout(10):
        while not runtime.ready:
            await asyncio.sleep(0.02)
    return runtime


async def stamps(sessions: Sessions) -> list[tuple[int, float]]:
    async with sessions() as session:
        rows = await session.execute(
            text("SELECT seq, EXTRACT(EPOCH FROM created_at)::float8 FROM balls ORDER BY seq")
        )
        return [(int(r[0]), float(r[1])) for r in rows]


async def seqs(sessions: Sessions) -> list[int]:
    return [s for s, _ in await stamps(sessions)]


async def until_async(predicate: Callable[[], Awaitable[bool]], timeout: float = 10.0) -> None:
    async with asyncio.timeout(timeout):
        while not await predicate():
            await asyncio.sleep(0.05)


async def test_automatic_delivery_keeps_the_configured_cadence(
    fast_stream: Sessions, live_database: str
) -> None:
    runtime = await start_runtime(fast_stream, live_database, "a")
    try:
        await asyncio.sleep(5.2)
    finally:
        await runtime.stop()
    rows = await stamps(fast_stream)
    gaps = [b - a for (_, a), (_, b) in itertools.pairwise(rows)]
    assert len(rows) >= 9, rows
    assert [s for s, _ in rows] == list(range(1, len(rows) + 1))
    assert max(gaps) < 0.65, gaps  # nominal 0.5 s; never a long pause
    assert min(gaps) > 0.40, gaps  # and never a catch-up burst
    assert abs(sum(gaps) / len(gaps) - 0.5) < 0.05  # fixed-rate schedule: no drift
    assert runtime.max_tick_gap_s < 0.65


async def test_nominal_default_interval_is_2800_ms(sessions: Sessions) -> None:
    service = make_service(sessions)
    await service.initialize()
    interval, age = await service.interval_and_age()
    assert interval == 2.8 and age is None


async def test_two_instances_produce_one_gap_free_stream(
    fast_stream: Sessions, live_database: str
) -> None:
    a = await start_runtime(fast_stream, live_database, "a")
    b = await start_runtime(fast_stream, live_database, "b")
    try:
        await asyncio.sleep(4.0)
        assert [a.lease is not None, b.lease is not None].count(True) == 1  # exactly one leader
    finally:
        await asyncio.gather(a.stop(), b.stop())
    all_seqs = await seqs(fast_stream)
    assert all_seqs == list(range(1, len(all_seqs) + 1))  # no duplicates, no gaps
    assert len(all_seqs) <= 10  # one writer: roughly 4 s / 0.5 s, not double
    assert a.ticks == 0 or b.ticks == 0 or a.ticks + b.ticks == len(all_seqs)


async def test_the_follower_hub_sees_every_delivery_without_a_bus(
    fast_stream: Sessions, live_database: str
) -> None:
    leader = await start_runtime(fast_stream, live_database, "a")
    await asyncio.sleep(0.4)  # let a become leader first
    follower = await start_runtime(fast_stream, live_database, "b")
    try:
        await asyncio.sleep(3.0)
        db_last = (await seqs(fast_stream))[-1]
        # the follower never ticked, so only reconciliation can have told it
        assert follower.ticks == 0 and leader.ticks > 0
        assert follower.hub.channels["demo"].last_seq >= db_last - 1
    finally:
        await asyncio.gather(leader.stop(), follower.stop())


async def test_graceful_stop_releases_the_lease_for_quick_takeover(
    fast_stream: Sessions, live_database: str
) -> None:
    a = await start_runtime(fast_stream, live_database, "a")
    await until_async(lambda: _has(a))
    b = await start_runtime(fast_stream, live_database, "b")
    before = len(await seqs(fast_stream))
    started = time.monotonic()
    await a.stop()
    try:
        await until_async(lambda: _has(b), timeout=3)
        assert time.monotonic() - started < 1.5  # well inside the 1 s ttl plus retry slack
        await until_async(lambda: _grew(fast_stream, before + 2), timeout=6)
    finally:
        await b.stop()
    all_seqs = await seqs(fast_stream)
    assert all_seqs == list(range(1, len(all_seqs) + 1))


async def _has(runtime: LiveRuntime) -> bool:
    return runtime.lease is not None


async def _grew(sessions: Sessions, size: int) -> bool:
    return len(await seqs(sessions)) >= size


async def test_a_crashed_leader_is_replaced_after_its_lease_expires(
    fast_stream: Sessions, live_database: str
) -> None:
    a = await start_runtime(fast_stream, live_database, "a")
    await until_async(lambda: _has(a))
    b = await start_runtime(fast_stream, live_database, "b")
    # "kill -9": the tasks vanish and nothing is released
    for task in (a._supervisor_task, a._bootstrap_task):
        assert task is not None
        task.cancel()
    await asyncio.gather(*(t for t in (a._supervisor_task,) if t), return_exceptions=True)
    before = len(await seqs(fast_stream))
    try:
        await until_async(lambda: _has(b), timeout=5)
        await until_async(lambda: _grew(fast_stream, before + 3), timeout=8)
    finally:
        await b.stop()
        await a.hub.stop()
    all_seqs = await seqs(fast_stream)
    assert all_seqs == list(range(1, len(all_seqs) + 1))


async def test_restart_continues_without_a_burst(fast_stream: Sessions, live_database: str) -> None:
    first = await start_runtime(fast_stream, live_database, "a")
    await asyncio.sleep(1.8)
    await first.stop()
    rows = await stamps(fast_stream)
    last_seq, last_at = rows[-1]
    second = await start_runtime(fast_stream, live_database, "b")
    try:
        await asyncio.sleep(2.2)
    finally:
        await second.stop()
    after = [r for r in await stamps(fast_stream) if r[0] > last_seq]
    assert after and after[0][0] == last_seq + 1
    assert after[0][1] - last_at >= 0.3  # the remaining interval is respected after a restart
    gaps = [b - a for (_, a), (_, b) in itertools.pairwise(after)]
    assert not gaps or min(gaps) > 0.4


async def test_long_downtime_gives_one_immediate_delivery_not_a_backlog(
    fast_stream: Sessions, live_database: str
) -> None:
    service = make_service(fast_stream)
    await service.tick()
    await asyncio.sleep(2.0)  # "downtime": four intervals pass with no simulator running
    runtime = await start_runtime(fast_stream, live_database, "a")
    try:
        await asyncio.sleep(0.35)
    finally:
        await runtime.stop()
    assert len(await seqs(fast_stream)) == 2  # exactly one catch-up delivery


async def test_transient_database_errors_are_retried_without_a_burst(
    fast_stream: Sessions, live_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_tick = LiveService.tick
    failures = {"left": 3}

    async def flaky(self: LiveService, **kwargs: Any) -> TickResult:
        if failures["left"] > 0:
            failures["left"] -= 1
            raise OperationalError("SELECT 1", {}, ConnectionResetError("db restarting"))
        return await real_tick(self, **kwargs)

    monkeypatch.setattr(LiveService, "tick", flaky)
    runtime = await start_runtime(fast_stream, live_database, "a")
    try:
        await asyncio.sleep(4.0)
    finally:
        await runtime.stop()
    assert runtime.tick_failures == 3
    rows = await stamps(fast_stream)
    assert rows and [s for s, _ in rows] == list(range(1, len(rows) + 1))
    gaps = [b - a for (_, a), (_, b) in itertools.pairwise(rows)]
    assert not gaps or min(gaps) > 0.4  # after the outage: resumes at the normal pace


async def test_stop_releases_the_lease_and_leaves_no_tasks(
    fast_stream: Sessions, live_database: str
) -> None:
    before = {t for t in asyncio.all_tasks() if not t.done()}
    runtime = await start_runtime(fast_stream, live_database, "a")
    await until_async(lambda: _has(runtime))
    await runtime.stop()
    async with fast_stream() as session:
        active = await session.scalar(
            text("SELECT COALESCE(expires_at > clock_timestamp(), false) FROM simulator_leases")
        )
    assert active is False
    await asyncio.sleep(0.05)
    leftovers = {t for t in asyncio.all_tasks() if not t.done()} - before
    assert not leftovers, leftovers


async def test_invariant_violation_abandons_the_cycle_and_the_stream_continues(
    fast_stream: Sessions, live_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from krikbuzz.domain.cricket.errors import InvariantViolation

    real_tick = LiveService.tick
    state = {"raised": False}

    async def broken(self: LiveService, **kwargs: Any) -> TickResult:
        if not state["raised"] and len(await seqs(fast_stream)) >= 2:
            state["raised"] = True
            raise InvariantViolation("simulated bug")
        return await real_tick(self, **kwargs)

    monkeypatch.setattr(LiveService, "tick", broken)
    runtime = await start_runtime(fast_stream, live_database, "a")
    try:
        await asyncio.sleep(3.5)
    finally:
        await runtime.stop()
    async with fast_stream() as session:
        statuses = (
            await session.execute(
                text("SELECT cycle_no, status FROM match_cycles ORDER BY cycle_no")
            )
        ).all()
    assert [(r[0], r[1]) for r in statuses][:2] == [(1, "abandoned"), (2, "live")]
    all_seqs = await seqs(fast_stream)
    assert all_seqs == list(range(1, len(all_seqs) + 1)) and len(all_seqs) >= 4


async def _unused() -> AsyncIterator[None]:  # keeps typing imports honest in strict mode
    yield
