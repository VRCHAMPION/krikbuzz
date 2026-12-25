"""Phase 13 distributed regression tests: Redis resilience, cycle sync, dedup, failover, concurrency."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import pytest
import pytest_asyncio
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.chat.moderation import ModerationDecision, ModerationService
from krikbuzz.app.chat.service import ChatService
from krikbuzz.app.live.bus import RedisBus
from krikbuzz.app.live.hub import Hub
from krikbuzz.app.live.payload import control_frame
from krikbuzz.app.live.runtime import LiveRuntime
from krikbuzz.app.live.service import LiveService
from krikbuzz.errors import AppError
from krikbuzz.infra.db import commentary as commentary_db
from krikbuzz.infra.db.live import PgBallStore
from tests.conftest import make_settings
from tests.live.hub_helpers import FakeConn, MemStore, until

REDIS_URL = os.environ.get("REDIS_TEST_URL", "redis://127.0.0.1:6380/0")


@pytest_asyncio.fixture
async def redis_client() -> Any:
    client = Redis.from_url(REDIS_URL, socket_connect_timeout=1, socket_timeout=2)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip("Redis is not reachable for tests")
    yield client
    await client.aclose()


# --- Redis malformed message resilience & metrics ----------------------------------------------


async def test_redis_bus_survives_malformed_messages_and_delivers_valid_ones(
    redis_client: Redis,
) -> None:
    topic = f"krikbuzz:p13:mal:{os.getpid()}"
    store = MemStore(0)
    hub = Hub(store, tail_poll_s=60.0, heartbeat_s=60.0)
    await hub.start()
    bus = RedisBus(redis_client, "sub", topic=topic)
    events: list[str] = []

    async def on_event(frame: str) -> None:
        events.append(frame)
        hub.channels["demo"].ingest_event(frame)

    async def catch_up() -> None:
        await hub.channels["demo"].poll_once()

    await bus.start(hub.channels["demo"].ingest, on_event, catch_up)
    try:
        await until(lambda: bus.connected, timeout=3.0)
        # Publish every class of malformed payload directly to Redis.
        bad_balls = [
            b"\xff\xfe",
            "no-newline-at-all",
            "\n1\n{}",
            "other\nnot-a-number\n{}",
            "other\n0\n{}",
            "other\n1\nnot-json",
            'other\n1\n{"seq":99}',
        ]
        bad_events = [
            "other\nnot-json",
            'other\n{"missing_type":true}',
            "other\n[1,2,3]",
        ]
        for msg in bad_balls:
            await redis_client.publish(f"{topic}:ball", msg)
        for msg in bad_events:
            await redis_client.publish(f"{topic}:event", msg)

        # Wait briefly and send a valid ball + event on the SAME connection.
        valid_ball = store.add(1)
        await redis_client.publish(f"{topic}:ball", f"other\n1\n{valid_ball}")
        valid_ev = control_frame("chat", matchId="demo", message={"id": "1", "cursor": 1})
        await redis_client.publish(f"{topic}:event", f"other\n{valid_ev}")

        await until(lambda: hub.channels["demo"].last_seq == 1 and len(events) == 1, timeout=3.0)
        m = bus.metrics()
        assert m["connected"] is True
        assert m["malformedMessages"] == len(bad_balls) + len(bad_events)
        assert m["receivedBalls"] == 1
        assert m["receivedEvents"] == 1
    finally:
        await bus.stop()
        assert bus.connected is False
        await hub.stop()


# --- Hub monotonic cycle protection, deduplication & same-sequence cycle sync -----------------


class _CycleAwareStore(MemStore):
    def __init__(self, initial: int = 0) -> None:
        super().__init__(initial)
        self.cycle_info: tuple[int, int] = (1, 1)

    async def current_cycle(self) -> tuple[int, int] | None:
        return self.cycle_info


async def test_channel_blocks_stale_cycles_deduplicates_events_and_syncs_cycle() -> None:
    store = _CycleAwareStore(0)
    hub = Hub(store, tail_poll_s=60.0, heartbeat_s=60.0)
    await hub.start()
    ch = hub.channels["demo"]
    conn = FakeConn()
    task = asyncio.create_task(ch.serve(conn, None))
    try:
        await conn.wait_for("replay_complete")
        # Initial cycle loaded via poll_once without emitting a spurious transition.
        await ch.poll_once()
        assert ch.cycle == 1

        # Same-sequence cycle advance (admin new_match while Redis is down!).
        store.cycle_info = (2, 1)
        await ch.poll_once()
        assert ch.cycle == 2
        assert ch.stats["cycle_syncs"] == 1
        await conn.wait_for("match_transition")

        # Stale cycle_started (cycle=1) MUST be ignored (no state regression, no frame emitted).
        stale = control_frame(
            "match_transition", event="cycle_started", cycle=1, innings=1, ballSeq=None, result=None
        )
        ch.ingest_event(stale)
        assert ch.cycle == 2

        # Exact duplicate chat/commentary event emitted once; distinct status updates both emit.
        chat_f = control_frame("chat", matchId="demo", message={"id": "7", "cursor": 7})
        ch.ingest_event(chat_f)
        ch.ingest_event(chat_f)
        c_del = control_frame("commentary", matchId="demo", cycle=2, ballSeq=1, status="delayed")
        c_rdy = control_frame(
            "commentary", matchId="demo", cycle=2, ballSeq=1, status="ready", commentary="Dot ball."
        )
        ch.ingest_event(c_del)
        ch.ingest_event(c_rdy)
        # Heartbeats are never suppressed by dedup.
        ch.heartbeat()
        ch.heartbeat()
        await asyncio.sleep(0.05)

        chats = [m for m in conn.sent if m["type"] == "chat"]
        comms = [m for m in conn.sent if m["type"] == "commentary"]
        hbs = [m for m in conn.sent if m["type"] == "heartbeat"]
        assert len(chats) == 1
        assert [m["status"] for m in comms] == ["delayed", "ready"]
        assert len(hbs) == 2
        assert ch.stats["event_duplicates"] >= 2
    finally:
        conn.disconnect()
        await task
        await hub.stop()


# --- PostgreSQL multi-instance leadership, failover, chat limit & commentary claims ------------


@pytest.mark.db
async def test_runtime_publish_outbox_survives_transient_db_error(
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = make_settings(
        database_url="postgresql+asyncpg://unused/unused_test", simulator_enabled=False
    )
    rt = LiveRuntime(sessions, settings, instance_id="rt-outbox-err")
    await rt.service.initialize()
    await rt.hub.start()
    try:

        async def boom(_ids: list[int]) -> None:
            raise TimeoutError("simulated transient DB blip")

        monkeypatch.setattr(rt.service, "publish_outbox", boom)
        frame = control_frame("chat", matchId="demo", message={"id": "99", "cursor": 99})
        # Must NOT raise out of publish_outbox_frames (prevents spurious leader loss).
        await rt.publish_outbox_frames([(1, frame)])
    finally:
        await rt.stop()


@pytest.mark.db
async def test_two_runtimes_single_leader_failover_and_same_seq_new_match(
    sessions: async_sessionmaker[AsyncSession],
    redis_client: Redis,
) -> None:
    topic = f"krikbuzz:p13:lead:{os.getpid()}"
    settings = make_settings(
        database_url="postgresql+asyncpg://unused/unused_test",
        live_enabled=True,
        simulator_enabled=True,
        simulator_interval_ms=600,
        lease_ttl_s=2.0,
        lease_renew_s=0.4,
        tail_poll_ms=250,
    )
    a = LiveRuntime(
        sessions, settings, bus=RedisBus(redis_client, "node-a", topic=topic), instance_id="node-a"
    )
    b = LiveRuntime(
        sessions, settings, bus=RedisBus(redis_client, "node-b", topic=topic), instance_id="node-b"
    )
    a.start()
    b.start()
    try:
        await until(lambda: a.ready and b.ready, timeout=5.0)
        await until(lambda: (a.lease is not None) ^ (b.lease is not None), timeout=5.0)
        leader = a if a.lease is not None else b
        follower = b if leader is a else a
        assert leader.lease is not None and follower.lease is None

        # Wait for at least 2 committed deliveries; both runtimes converge on the same seq!
        await until(lambda: leader.hub.channels["demo"].last_seq >= 2, timeout=6.0)
        await until(
            lambda: follower.hub.channels["demo"].last_seq >= leader.hub.channels["demo"].last_seq,
            timeout=3.0,
        )

        # Follower triggers same-sequence admin new_match; both converge on cycle 2.
        change = await follower.new_match(None, reason="admin")
        assert change.cycle_no == 2
        await until(lambda: leader.hub.channels["demo"].cycle == 2, timeout=3.0)
        assert follower.hub.channels["demo"].cycle == 2

        # Stop leader cleanly -> follower takes over seamlessly and advances seq without gap.
        seq_before = max(
            leader.hub.channels["demo"].last_seq, follower.hub.channels["demo"].last_seq
        )
        await leader.stop()
        await until(lambda: follower.lease is not None, timeout=6.0)
        await until(lambda: follower.hub.channels["demo"].last_seq > seq_before, timeout=6.0)

        # Verify DB delivery sequence is strictly contiguous 1..N with zero duplicates.
        async with sessions() as s:
            row = (
                await s.execute(
                    text("SELECT count(*), min(seq), max(seq) FROM balls WHERE stream_id = 1")
                )
            ).one()
        assert int(row[0]) == int(row[2]) and int(row[1]) == 1
        assert follower.leadership_changes >= 1
    finally:
        await a.stop()
        await b.stop()


class _AllowMod(ModerationService):
    def __init__(self) -> None:
        super().__init__(None)

    async def moderate(self, text: str) -> ModerationDecision:
        return ModerationDecision(
            allowed=True, category="none", provider="mock", latency_ms=1, confidence=0.99
        )


@pytest.mark.db
async def test_chat_rate_limit_cannot_be_bypassed_across_instances(
    sessions: async_sessionmaker[AsyncSession],
    service: LiveService,
) -> None:
    import uuid

    uid = uuid.uuid4()
    async with sessions() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO users (id, email, name, password_hash) "
                "VALUES (:id, 'dist@example.test', 'Dist Fan', 'h')"
            ),
            {"id": uid},
        )
    svc_a = ChatService(sessions, _AllowMod())
    svc_b = ChatService(sessions, _AllowMod())

    # Alternate submissions between independent ChatService instances: 5 succeed, 6th gets 429!
    for i in range(5):
        svc = svc_a if i % 2 == 0 else svc_b
        msg = await svc.post_message(
            match_id="demo", user_id=uid, raw_text=f"Shot {i}!", runtime=None
        )
        assert msg["cursor"] == i + 1

    with pytest.raises(AppError) as exc:
        await svc_b.post_message(
            match_id="demo", user_id=uid, raw_text="Sixth rapid message", runtime=None
        )
    assert exc.value.status_code == 429


@pytest.mark.db
async def test_concurrent_commentary_claims_never_duplicate_or_overwrite(
    sessions: async_sessionmaker[AsyncSession],
    service: LiveService,
) -> None:
    await service.tick()
    await service.tick()
    await service.tick()
    await service.tick()

    async def claim_batch() -> list[int]:
        async with sessions() as s, s.begin():
            jobs = await commentary_db.claim_jobs(s, limit=4, live_lane=True)
            return [j.seq for j in jobs]

    claimed_a, claimed_b = await asyncio.gather(claim_batch(), claim_batch())
    assert set(claimed_a).isdisjoint(set(claimed_b))
    assert sorted(claimed_a + claimed_b) == [1, 2, 3, 4]


@pytest.mark.db
async def test_pg_ball_store_current_cycle_matches_db(
    sessions: async_sessionmaker[AsyncSession],
    service: LiveService,
) -> None:
    store = PgBallStore(sessions)
    assert await store.current_cycle() == (1, 1)
    await service.tick()
    await service.new_match(actor=None, reason="admin")
    info = await store.current_cycle()
    assert info == (2, 2)
    assert json.loads((await store.fetch_after(0, 1, 1))[0][1])["seq"] == 1
