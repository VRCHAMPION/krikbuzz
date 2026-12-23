"""Redis Pub/Sub only speeds delivery up; PostgreSQL (here: the shared store) stays the truth.

Needs a Redis server (REDIS_TEST_URL, default redis://127.0.0.1:6380/0); skipped when absent.
"""

import asyncio
import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from redis.asyncio import Redis

from krikbuzz.app.live.bus import RedisBus
from krikbuzz.app.live.hub import Hub
from krikbuzz.app.live.payload import control_frame
from tests.live.hub_helpers import FakeConn, MemStore, until

REDIS_URL = os.environ.get("REDIS_TEST_URL", "redis://127.0.0.1:6380/0")


@pytest_asyncio.fixture
async def redis() -> AsyncIterator[Redis]:
    client = Redis.from_url(REDIS_URL, socket_connect_timeout=1, socket_timeout=2)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip("Redis is not reachable for tests")
    yield client
    await client.aclose()


class Node:
    """One application instance: its own hub and bus, sharing the log with the others."""

    def __init__(self, store: MemStore, redis: Redis, name: str, poll_s: float) -> None:
        self.hub = Hub(store, tail_poll_s=poll_s, heartbeat_s=60)
        self.channel = self.hub.channels["demo"]
        self.bus = RedisBus(redis, name, topic=f"krikbuzz:test:{os.getpid()}")
        self.name = name

    async def start(self) -> None:
        await self.hub.start()

        async def on_event(frame: str) -> None:
            self.channel.ingest_event(frame)

        async def catch_up() -> None:
            await self.channel.poll_once()

        await self.bus.start(self.channel.ingest, on_event, catch_up)
        await until(lambda: self.bus.connected)

    async def stop(self) -> None:
        await self.bus.stop()
        await self.hub.stop()


async def two_nodes(redis: Redis, poll_s: float = 60.0) -> tuple[MemStore, Node, Node]:
    store = MemStore(0)
    a, b = Node(store, redis, "a", poll_s), Node(store, redis, "b", poll_s)
    await a.start()
    await b.start()
    return store, a, b


async def test_a_commit_on_one_instance_reaches_the_other_through_redis(redis: Redis) -> None:
    store, a, b = await two_nodes(redis)  # polling is effectively off: only Redis can deliver
    try:
        conn = FakeConn()
        task = asyncio.create_task(b.channel.serve(conn, None))
        await conn.wait_for("replay_complete")
        payload = store.add(1)
        await a.channel.ingest(1, payload)
        await a.bus.publish_ball(1, payload)
        await until(lambda: conn.balls() == [1], timeout=2)
        assert a.channel.stats["duplicates"] == 0  # its own echo is filtered by origin
        conn.disconnect()
        await task
    finally:
        await a.stop()
        await b.stop()


async def test_a_lost_publication_is_recovered_when_the_next_one_arrives(redis: Redis) -> None:
    store, a, b = await two_nodes(redis)
    try:
        conn = FakeConn()
        task = asyncio.create_task(b.channel.serve(conn, None))
        await conn.wait_for("replay_complete")
        store.add(1)
        store.add(2)  # the publication for 1 and 2 never happens
        payload = store.add(3)
        await a.bus.publish_ball(3, payload)
        await until(lambda: conn.balls() == [1, 2, 3], timeout=2)  # gap filled from the log
        conn.disconnect()
        await task
    finally:
        await a.stop()
        await b.stop()


async def test_a_lost_last_publication_is_recovered_by_the_poll(redis: Redis) -> None:
    store, a, b = await two_nodes(redis, poll_s=0.25)
    try:
        conn = FakeConn()
        task = asyncio.create_task(b.channel.serve(conn, None))
        await conn.wait_for("replay_complete")
        store.add(1)  # committed, Redis message lost, and nothing follows it
        await until(lambda: conn.balls() == [1], timeout=2)  # within a poll interval
        conn.disconnect()
        await task
    finally:
        await a.stop()
        await b.stop()


async def test_events_cross_instances(redis: Redis) -> None:
    _store, a, b = await two_nodes(redis)
    try:
        conn = FakeConn()
        task = asyncio.create_task(b.channel.serve(conn, None))
        await conn.wait_for("replay_complete")
        frame = control_frame(
            "match_transition", event="cycle_started", cycle=2, innings=1, ballSeq=None, result=None
        )
        await a.bus.publish_event(frame)
        await conn.wait_for("match_transition")
        assert b.channel.cycle == 2
        conn.disconnect()
        await task
    finally:
        await a.stop()
        await b.stop()


async def test_with_redis_unreachable_the_poll_alone_keeps_clients_current() -> None:
    store = MemStore(0)
    dead = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2, socket_timeout=0.2)
    node = Node(store, dead, "solo", 0.25)
    await node.hub.start()
    await node.bus.start(node.channel.ingest, lambda f: asyncio.sleep(0), lambda: asyncio.sleep(0))
    try:
        conn = FakeConn()
        task = asyncio.create_task(node.channel.serve(conn, None))
        await conn.wait_for("replay_complete")
        await node.bus.publish_ball(1, store.add(1))  # fails quietly
        await until(lambda: conn.balls() == [1], timeout=2)
        assert node.bus.connected is False
        conn.disconnect()
        await task
    finally:
        await node.bus.stop()
        await node.hub.stop()
        await dead.aclose()
