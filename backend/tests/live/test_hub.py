"""Hub behaviour: ordered fan-out, gap-free replay-to-live handover, slow clients, recovery.

No database or sockets: the delivery log and the connection are in-memory fakes, and races
are forced at exact points by hooks that run while a frame is being sent.
"""

import asyncio
import random
from typing import Any

import pytest

from krikbuzz.app.live.hub import (
    CLOSE_RESTART,
    CLOSE_SLOW_CONSUMER,
    Hub,
    MatchChannel,
)
from tests.live.hub_helpers import (
    FakeConn,
    MemStore,
    ball_json,
    commit,
    loaded_channel,
    until,
)


async def start(channel: MatchChannel, conn: FakeConn, since: int | None) -> asyncio.Task[None]:
    return asyncio.create_task(channel.serve(conn, since))


async def stop(channel: MatchChannel, task: asyncio.Task[None], conn: FakeConn) -> None:
    conn.disconnect()
    await asyncio.wait_for(task, 3)
    assert not channel.subscribers


# ------------------------------------------------------------------- handover


async def test_brief_example_applies_101_to_112_exactly_once_in_order() -> None:
    store = MemStore(110)  # the client last saw 100; 101..110 committed while it was away
    channel = await loaded_channel(store)

    async def during_replay(message: dict[str, Any]) -> None:
        if message["type"] == "ball" and message["seq"] == 105:
            await commit(store, channel, 111)  # 111 and 112 commit while the replay is running
            await commit(store, channel, 112)

    conn = FakeConn(during_replay)
    task = await start(channel, conn, 100)
    await conn.wait_for("replay_complete")
    assert conn.balls() == list(range(101, 113))
    done = conn.of("replay_complete")[0]
    assert (done["fromSeq"], done["toSeq"], done["count"]) == (101, 112, 12)
    assert conn.types()[0] == "sync" and conn.of("sync")[0]["latestSeq"] == 110

    await commit(store, channel, 113)  # live from here on
    await until(lambda: 113 in conn.balls())
    assert conn.balls() == list(range(101, 114))
    await stop(channel, task, conn)


@pytest.mark.parametrize("seed", range(40))
async def test_randomised_interleavings_never_gap_or_duplicate(seed: int) -> None:
    """New deliveries commit at random moments while replay, drain and the switch to live are
    running. Whatever the interleaving, the client must see since+1.. in order, once each."""
    rng = random.Random(seed)
    base = rng.randrange(5, 60)
    since = rng.randrange(0, base)
    store = MemStore(base)
    channel = await loaded_channel(
        store, ring_size=rng.choice([4, 4096]), pending_max=rng.choice([2, 3, 1000]), chunk=7
    )
    next_seq = base + 1
    budget = 25

    async def chaos(message: dict[str, Any]) -> None:
        nonlocal next_seq, budget
        for _ in range(rng.choice([0, 0, 1, 2, 5])):
            if budget <= 0:
                return
            budget -= 1
            await commit(store, channel, next_seq)
            next_seq += 1
        await asyncio.sleep(0)

    conn = FakeConn(chaos)
    task = await start(channel, conn, since)
    await conn.wait_for("replay_complete")
    while budget > 0:  # keep committing live as well
        await commit(store, channel, next_seq)
        next_seq += 1
        budget -= 1
        await asyncio.sleep(0)
    await until(lambda: len(conn.balls()) >= next_seq - 1 - since)
    assert conn.balls() == list(range(since + 1, next_seq))
    await stop(channel, task, conn)


async def test_buffer_overflow_during_replay_recovers_from_the_database() -> None:
    store = MemStore(30)
    channel = await loaded_channel(store, pending_max=3)

    async def burst(message: dict[str, Any]) -> None:
        if message["type"] == "ball" and message["seq"] == 10:
            for seq in range(31, 41):  # ten deliveries into a three-frame buffer
                await commit(store, channel, seq)

    conn = FakeConn(burst)
    task = await start(channel, conn, 0)
    await conn.wait_for("replay_complete")
    assert conn.balls() == list(range(1, 41))
    await stop(channel, task, conn)


async def test_replay_larger_than_the_ring_comes_from_the_database() -> None:
    store = MemStore(50)
    channel = await loaded_channel(store, ring_size=4, chunk=8)
    conn = FakeConn()
    task = await start(channel, conn, 3)
    await conn.wait_for("replay_complete")
    assert conn.balls() == list(range(4, 51))
    assert store.fetches >= 5  # several keyset chunks
    await stop(channel, task, conn)


async def test_recent_replay_is_served_from_memory() -> None:
    store = MemStore(50)
    channel = await loaded_channel(store)
    store.fetches = 0
    conn = FakeConn()
    task = await start(channel, conn, 40)
    await conn.wait_for("replay_complete")
    assert conn.balls() == list(range(41, 51))
    assert store.fetches == 0
    await stop(channel, task, conn)


async def test_repeated_reconnects_each_continue_from_their_last_sequence() -> None:
    store = MemStore(10)
    channel = await loaded_channel(store)
    last = 4
    for round_no in range(5):
        conn = FakeConn()
        task = await start(channel, conn, last)
        await conn.wait_for("replay_complete")
        await commit(store, channel, 11 + round_no)
        target = 11 + round_no
        await until(lambda c=conn, n=target: n in c.balls())  # type: ignore[misc]
        assert conn.balls() == list(range(last + 1, 12 + round_no))
        last = conn.balls()[-1]
        await stop(channel, task, conn)


# ------------------------------------------------------- parameters at connect time


async def test_up_to_date_client_gets_an_empty_replay() -> None:
    channel = await loaded_channel(MemStore(10))
    conn = FakeConn()
    task = await start(channel, conn, 10)
    await conn.wait_for("replay_complete")
    done = conn.of("replay_complete")[0]
    assert (done["fromSeq"], done["toSeq"], done["count"]) == (None, None, 0)
    assert conn.balls() == []
    await stop(channel, task, conn)


async def test_client_ahead_of_the_stream_is_told_to_resync() -> None:
    channel = await loaded_channel(MemStore(10))
    conn = FakeConn()
    task = await start(channel, conn, 5000)
    await conn.wait_for("replay_complete")
    sync = conn.of("sync")[0]
    assert sync["sinceAhead"] is True and sync["latestSeq"] == 10
    assert conn.balls() == []
    await stop(channel, task, conn)


async def test_without_since_the_client_only_gets_live_deliveries() -> None:
    store = MemStore(10)
    channel = await loaded_channel(store)
    conn = FakeConn()
    task = await start(channel, conn, None)
    await conn.wait_for("replay_complete")
    await commit(store, channel, 11)
    await until(lambda: conn.balls() == [11])
    await stop(channel, task, conn)


async def test_sync_frame_describes_the_stream() -> None:
    store = MemStore(0)
    store.add(1, cycle=3)
    store.add(2, cycle=3)
    channel = await loaded_channel(store)
    conn = FakeConn()
    task = await start(channel, conn, 0)
    await conn.wait_for("replay_complete")
    sync = conn.of("sync")[0]
    assert (sync["v"], sync["matchId"], sync["cycle"], sync["cycleStartSeq"]) == (1, "demo", 3, 1)
    assert "serverTime" in sync
    await stop(channel, task, conn)


# ------------------------------------------------------- notifications and recovery


async def test_duplicate_notifications_are_applied_once() -> None:
    store = MemStore(5)
    channel = await loaded_channel(store)
    conn = FakeConn()
    task = await start(channel, conn, 5)
    await conn.wait_for("replay_complete")
    payload = store.add(6)
    await asyncio.gather(*(channel.ingest(6, payload) for _ in range(5)))
    await channel.ingest(3, store.rows[3])  # an old one arriving late
    await until(lambda: conn.balls() == [6])
    await asyncio.sleep(0.05)
    assert conn.balls() == [6]
    assert channel.stats["duplicates"] >= 5
    await stop(channel, task, conn)


async def test_out_of_order_notification_fills_the_gap_first() -> None:
    store = MemStore(5)
    channel = await loaded_channel(store)
    conn = FakeConn()
    task = await start(channel, conn, 5)
    await conn.wait_for("replay_complete")
    store.add(6)
    store.add(7)
    store.add(8)
    await channel.ingest(8, store.rows[8])  # 8 is announced before 6 and 7
    await channel.ingest(6, store.rows[6])  # and the late ones are then duplicates
    await channel.ingest(7, store.rows[7])
    await until(lambda: conn.balls() == [6, 7, 8])
    assert channel.stats["gap_fills"] == 1
    await stop(channel, task, conn)


async def test_missing_notification_is_found_by_the_reconciliation_poll() -> None:
    store = MemStore(5)
    channel = await loaded_channel(store)
    conn = FakeConn()
    task = await start(channel, conn, 5)
    await conn.wait_for("replay_complete")
    store.add(6)  # committed, but no notification ever arrives
    store.add(7)
    assert await channel.poll_once() == 2
    await until(lambda: conn.balls() == [6, 7])
    assert await channel.poll_once() == 0  # nothing new: an idle poll is one cheap query
    await stop(channel, task, conn)


async def test_hub_poll_loop_recovers_without_any_notification() -> None:
    store = MemStore(3)
    hub = Hub(store, tail_poll_s=0.02, heartbeat_s=60)
    await hub.start()
    channel = hub.channels["demo"]
    conn = FakeConn()
    task = await start(channel, conn, 3)
    await conn.wait_for("replay_complete")
    store.add(4)
    await until(lambda: conn.balls() == [4])
    store.fail = True  # the database goes away: polls fail but the loop survives
    await until(lambda: hub.poll_failures >= 2)
    store.fail = False
    store.add(5)
    await until(lambda: conn.balls() == [4, 5])
    await stop(channel, task, conn)
    await hub.stop()


# -------------------------------------------------------------- slow and gone clients


async def test_a_stuck_client_is_closed_and_never_delays_the_others() -> None:
    store = MemStore(0)
    channel = await loaded_channel(store, queue_size=5, send_timeout_s=0.3)
    stuck, healthy = FakeConn(), FakeConn()
    stuck_task = await start(channel, stuck, None)
    healthy_task = await start(channel, healthy, None)
    await stuck.wait_for("replay_complete")
    await healthy.wait_for("replay_complete")
    stuck.gate = asyncio.Event()  # the stuck peer stops reading: its sends never complete

    started = asyncio.get_running_loop().time()
    for seq in range(1, 31):
        await commit(store, channel, seq)
        await asyncio.sleep(0)  # a real stream gives the writers time to run between deliveries
    assert asyncio.get_running_loop().time() - started < 0.5  # broadcasting never waited

    await until(lambda: healthy.balls() == list(range(1, 31)))
    await asyncio.wait_for(stuck_task, 3)
    assert stuck.closed is not None and stuck.closed[0] == CLOSE_SLOW_CONSUMER
    assert channel.stats["slow_closed"] == 1
    assert len(channel.subscribers) == 1  # only the healthy client remains
    await stop(channel, healthy_task, healthy)


async def test_a_slow_client_can_recover_with_since() -> None:
    store = MemStore(0)
    channel = await loaded_channel(store, queue_size=3, send_timeout_s=0.2)
    slow = FakeConn()
    task = await start(channel, slow, None)
    await slow.wait_for("replay_complete")
    slow.gate = asyncio.Event()
    for seq in range(1, 21):
        await commit(store, channel, seq)
    await asyncio.wait_for(task, 3)
    got = slow.balls()
    resume = FakeConn()
    task2 = await start(channel, resume, got[-1] if got else 0)
    await resume.wait_for("replay_complete")
    assert resume.balls() == list(range((got[-1] if got else 0) + 1, 21))
    await stop(channel, task2, resume)


async def test_disconnect_removes_the_subscriber_and_leaks_no_tasks() -> None:
    store = MemStore(5)
    channel = await loaded_channel(store)
    before = len(asyncio.all_tasks())
    for _ in range(25):
        conn = FakeConn()
        task = await start(channel, conn, 0)
        await conn.wait_for("replay_complete")
        conn.disconnect()
        await asyncio.wait_for(task, 3)
    assert not channel.subscribers
    await asyncio.sleep(0.01)
    assert len(asyncio.all_tasks()) <= before


async def test_disconnect_during_replay_is_clean() -> None:
    store = MemStore(40)
    channel = await loaded_channel(store)

    class Dying(FakeConn):
        async def send_text(self, data: str) -> None:
            if len(self.sent) >= 5:
                raise ConnectionResetError
            await super().send_text(data)

    conn = Dying()
    await asyncio.wait_for(channel.serve(conn, 0), 3)
    assert not channel.subscribers
    assert len(conn.balls()) == 4  # sync + 4 balls, then the peer vanished


async def test_oversized_inbound_message_closes_the_connection() -> None:
    channel = await loaded_channel(MemStore(2), max_inbound_bytes=64)
    conn = FakeConn()
    task = await start(channel, conn, 2)
    await conn.wait_for("replay_complete")
    conn.inbound.put_nowait("ok")  # small client messages are ignored
    conn.inbound.put_nowait("x" * 200)
    await asyncio.wait_for(task, 3)
    assert conn.closed is not None and conn.closed[0] == 1009


async def test_shutdown_closes_every_client_with_1012() -> None:
    store = MemStore(3)
    hub = Hub(store, tail_poll_s=1, heartbeat_s=60)
    await hub.start()
    channel = hub.channels["demo"]
    conns = [FakeConn() for _ in range(3)]
    tasks = [await start(channel, c, 0) for c in conns]
    for c in conns:
        await c.wait_for("replay_complete")
    await hub.stop()
    await asyncio.gather(*tasks)
    assert [c.closed and c.closed[0] for c in conns] == [CLOSE_RESTART] * 3


# ----------------------------------------------------------- heartbeat and transitions


async def test_heartbeat_goes_only_to_live_clients() -> None:
    store = MemStore(3)
    channel = await loaded_channel(store)
    live_conn, replaying = FakeConn(), FakeConn()
    task = await start(channel, live_conn, 3)
    await live_conn.wait_for("replay_complete")
    channel.heartbeat()
    await live_conn.wait_for("heartbeat")
    beat = live_conn.of("heartbeat")[0]
    assert beat["latestSeq"] == 3 and "seq" not in beat  # only ball frames carry a top-level seq
    assert replaying.of("heartbeat") == []
    await stop(channel, task, live_conn)


async def test_final_delivery_is_followed_by_transition_frames_and_a_new_cycle() -> None:
    store = MemStore(3)
    channel = await loaded_channel(store)
    conn = FakeConn()
    task = await start(channel, conn, 3)
    await conn.wait_for("replay_complete")
    await commit(store, channel, 4, innings_end="all_out")
    result = {
        "type": "tie",
        "winnerId": None,
        "margin": None,
        "ballsRemaining": 0,
        "text": "Match tied",
    }
    await commit(store, channel, 5, innings=2, innings_end="overs_complete", result=result)
    await until(lambda: len(conn.of("match_transition")) == 3)
    events = [(m["event"], m["cycle"], m["ballSeq"]) for m in conn.of("match_transition")]
    assert events == [
        ("innings_ended", 1, 4),
        ("cycle_completed", 1, 5),
        ("cycle_started", 2, None),
    ]
    kinds = conn.types()
    assert kinds.index("match_transition") > kinds.index("ball")
    assert channel.cycle == 2 and channel.cycle_start_seq == 6
    for m in conn.of("match_transition"):
        assert "seq" not in m
    await stop(channel, task, conn)


async def test_admin_new_match_event_reaches_live_clients_and_updates_the_cycle() -> None:
    channel = await loaded_channel(MemStore(2))
    conn = FakeConn()
    task = await start(channel, conn, 2)
    await conn.wait_for("replay_complete")
    from krikbuzz.app.live.payload import control_frame

    channel.ingest_event(
        control_frame(
            "match_transition", event="cycle_started", cycle=2, innings=1, ballSeq=None, result=None
        )
    )
    await conn.wait_for("match_transition")
    assert channel.cycle == 2 and channel.cycle_start_seq == 3
    await stop(channel, task, conn)


async def test_every_ball_frame_is_the_stored_delivery_plus_type_and_version() -> None:
    store = MemStore(2)
    channel = await loaded_channel(store)
    conn = FakeConn()
    task = await start(channel, conn, 0)
    await conn.wait_for("replay_complete")
    stored = [__import__("json").loads(ball_json(s)) for s in (1, 2)]
    for sent, original in zip(conn.of("ball"), stored, strict=True):
        assert sent == {"type": "ball", "v": 1, **original}
    await stop(channel, task, conn)
