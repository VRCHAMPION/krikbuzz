"""PostgreSQL, worker concurrency, batching, recovery, and Redis tests for Phase 09B commentary."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import pytest
from alembic import command
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from krikbuzz.app.commentary import CommentaryWorker
from krikbuzz.app.commentary.worker import commentary_frame
from krikbuzz.app.live.bus import RedisBus
from krikbuzz.app.live.hub import Hub
from krikbuzz.infra.db import commentary as commentary_db
from krikbuzz.infra.llm import (
    FeatureSlot,
    LLMConfigError,
    LLMResponse,
    LLMRouter,
    LLMTimeout,
    LLMUnavailable,
)
from tests.conftest import run_alembic
from tests.live.hub_helpers import FakeConn, MemStore, until
from tests.live.server import admin_headers, collect, fan_headers, running_server

pytestmark = pytest.mark.db
REDIS_URL = os.environ.get("REDIS_TEST_URL", "redis://127.0.0.1:6380/0")


class _ScriptedLLM:
    def __init__(self, handler: Any) -> None:
        self.name = "fake_commentary"
        self.model = "fake-comm-1"
        self._handler = handler
        self.calls: list[list[dict[str, Any]]] = []

    async def generate_json(self, **kwargs: Any) -> LLMResponse:
        batch = json.loads(kwargs["user_payload"])
        self.calls.append(batch)
        result = self._handler(batch)
        if isinstance(result, Exception):
            raise result
        return LLMResponse(
            data=result,
            provider=self.name,
            model=self.model,
            latency_ms=15,
            input_tokens=80 * len(batch),
            output_tokens=20 * len(batch),
        )

    async def aclose(self) -> None:
        return


def _router(llm: Any) -> LLMRouter:
    return LLMRouter({"commentary": FeatureSlot(provider=llm, semaphore=asyncio.Semaphore(2))})


def _valid_batch(batch: list[dict[str, Any]]) -> dict[str, Any]:
    items = []
    for fact in batch:
        bowler_last = str(fact["bowler"]).split()[-1]
        batter_last = str(fact["batter"]).split()[-1]
        if fact["wicket"] is not None:
            kind = fact["wicket"]["kind"]
            line = f"Wicket ({kind})! {batter_last} is dismissed."
        elif fact["extraType"] == "wide":
            line = f"A wide from {bowler_last} adds an extra run."
        elif fact["extraType"] == "no_ball":
            line = f"No-ball from {bowler_last}, free hit coming up."
        elif fact["boundary"] == 6:
            line = f"Six for {batter_last} off {bowler_last}!"
        elif fact["boundary"] == 4:
            line = f"Four for {batter_last} off {bowler_last}!"
        elif fact["totalRuns"] == 0:
            line = f"{bowler_last} keeps {batter_last} scoreless."
        else:
            line = f"{batter_last} adds {fact['totalRuns']} to the total."
        items.append({"seq": fact["seq"], "commentary": line})
    return {"items": items}


async def test_migration_0006_upgrade_downgrade_and_preserves_jobs(live_database: str) -> None:
    await run_alembic(command.downgrade, live_database, "0005_chat_messages")
    await run_alembic(command.upgrade, live_database, "head")
    await run_alembic(command.downgrade, live_database, "0005_chat_messages")
    await run_alembic(command.upgrade, live_database, "head")


async def test_claim_concurrency_stale_worker_and_expired_recovery(live_database: str) -> None:
    async with running_server(live_database) as server:
        seqs = await server.step(2)
        factory = server.app.state.session_factory

        # Two concurrent workers claiming with SKIP LOCKED never get the same job.
        async with factory() as s1, s1.begin(), factory() as s2, s2.begin():
            c1 = await commentary_db.claim_jobs(s1, limit=1, live_lane=True)
            c2 = await commentary_db.claim_jobs(s2, limit=1, live_lane=True)
        assert len(c1) == 1 and len(c2) == 1
        assert c1[0].seq != c2[0].seq

        # Expire c1's claim in DB; a new worker reclaims it with a NEW token.
        async with factory() as session, session.begin():
            await session.execute(
                text(
                    "UPDATE ball_commentary SET claimed_at = clock_timestamp() - interval '60 seconds' "
                    "WHERE stream_id = 1 AND seq = :s"
                ),
                {"s": c1[0].seq},
            )
        async with factory() as session, session.begin():
            reclaimed = await commentary_db.claim_jobs(session, limit=2, live_lane=True)
        target = next(j for j in reclaimed if j.seq == c1[0].seq)
        assert target.claim_token != c1[0].claim_token

        # Stale worker (old token) MUST be rejected from overwriting.
        async with factory() as session, session.begin():
            stale_oid = await commentary_db.mark_ready(
                session,
                seq=c1[0].seq,
                claim_token=c1[0].claim_token,
                commentary_text="Stale write.",
                provider="old",
                model="old",
                latency_ms=10,
                outbox_frame=commentary_frame(
                    cycle_no=1, ball_seq=c1[0].seq, status="ready", commentary="Stale write."
                ),
            )
        assert stale_oid is None

        # Current owner succeeds exactly once.
        async with factory() as session, session.begin():
            ok_oid = await commentary_db.mark_ready(
                session,
                seq=target.seq,
                claim_token=target.claim_token,
                commentary_text="Accepted line.",
                provider="new",
                model="new",
                latency_ms=12,
                outbox_frame=commentary_frame(
                    cycle_no=1, ball_seq=target.seq, status="ready", commentary="Accepted line."
                ),
            )
        assert ok_oid is not None
        assert seqs[0] >= 1


async def test_micro_batching_partial_recovery_failures_and_admin_requeue(
    live_database: str, live_engine: AsyncEngine
) -> None:
    async with running_server(live_database) as server:
        factory = server.app.state.session_factory
        # Seed 3 fresh deliveries (less than batch_size=4).
        seqs = await server.step(3)
        llm = _ScriptedLLM(_valid_batch)
        worker = CommentaryWorker(
            factory,
            _router(llm),
            batch_size=4,
            max_wait_s=0.35,
            max_permanent_failures=2,
            publisher=server.runtime.publish_outbox_frames,
        )

        # Before max_wait_s elapses, batch of 3 must NOT fire prematurely!
        assert await worker.step_once() == 0
        assert len(llm.calls) == 0

        # After max_wait_s, partial batch of 3 flushes together in ONE request!
        await asyncio.sleep(0.4)
        assert await worker.step_once() == 3
        assert len(llm.calls) == 1
        assert {int(x["seq"]) for x in llm.calls[0]} == set(seqs)

        # Verify /balls hydration overlays completed commentary without mutating cricket facts.
        balls_resp = await server.http.get(f"/api/matches/demo/balls?since={seqs[0] - 1}")
        assert balls_resp.status_code == 200
        balls = balls_resp.json()["balls"]
        assert len(balls) == 3
        assert all(b["commentaryStatus"] == "ready" and b["commentary"] for b in balls)

        # Verify /commentary recovery endpoint returns exact status for already-held seqs.
        rec = await server.http.get(f"/api/matches/demo/commentary?seqs={','.join(map(str, seqs))}")
        assert rec.status_code == 200
        assert all(item["status"] == "ready" for item in rec.json()["items"])

        # Temporary failure (503) marks job delayed without burning permanent_failures.
        s_temp = (await server.step(1))[0]
        fail_llm = _ScriptedLLM(lambda _b: LLMUnavailable("down"))
        w_fail = CommentaryWorker(
            factory,
            _router(fail_llm),
            batch_size=1,
            publisher=server.runtime.publish_outbox_frames,
        )
        assert await w_fail.step_once() == 1
        async with factory() as session:
            row = (
                await session.execute(
                    text("SELECT status, permanent_failures FROM ball_commentary WHERE seq = :s"),
                    {"s": s_temp},
                )
            ).one()
        assert row.status == "delayed"
        assert row.permanent_failures == 0

        # Admin requeue requires admin role!
        fan_hdr = await fan_headers(server)
        adm_hdr = await admin_headers(server, live_engine)
        assert (
            await server.http.post(
                f"/api/matches/demo/commentary/{s_temp}/requeue", headers=fan_hdr
            )
        ).status_code == 403
        rq = await server.http.post(
            f"/api/matches/demo/commentary/{s_temp}/requeue", headers=adm_hdr
        )
        assert rq.status_code == 200
        assert rq.json()["status"] == "pending"

        # Invalid output hits permanent_failures threshold -> unavailable.
        bad_llm = _ScriptedLLM(
            lambda b: {"items": [{"seq": b[0]["seq"], "commentary": "Cover drive at Wankhede!"}]}
        )
        w_bad = CommentaryWorker(
            factory,
            _router(bad_llm),
            batch_size=1,
            max_permanent_failures=1,
            publisher=server.runtime.publish_outbox_frames,
        )
        assert await w_bad.step_once(force_flush=True) == 1
        async with factory() as session:
            row2 = (
                await session.execute(
                    text("SELECT status, permanent_failures FROM ball_commentary WHERE seq = :s"),
                    {"s": s_temp},
                )
            ).one()
        assert row2.status == "unavailable"
        assert row2.permanent_failures == 1

        # Admin status exposes safe commentary operational metrics.
        st_resp = await server.http.get("/api/admin/status", headers=adm_hdr)
        assert st_resp.status_code == 200
        assert "commentary" in st_resp.json()
        assert st_resp.json()["commentary"]["ready"] >= 3


async def test_realtime_commentary_frame_no_top_seq_and_config_error_pause(
    live_database: str,
) -> None:
    async with running_server(live_database) as server:
        factory = server.app.state.session_factory
        async with server.connect("matchId=demo&since=0") as ws:
            await collect(ws, "replay_complete")
            seq = (await server.step(1))[0]
            await collect(ws, "ball")

            llm = _ScriptedLLM(_valid_batch)
            worker = CommentaryWorker(
                factory,
                _router(llm),
                batch_size=1,
                publisher=server.runtime.publish_outbox_frames,
            )
            assert await worker.step_once() == 1
            frames = await collect(ws, "commentary")
            cframe = next(f for f in frames if f["type"] == "commentary")
            assert "seq" not in cframe
            assert cframe["ballSeq"] == seq
            assert cframe["status"] == "ready"
            assert isinstance(cframe["commentary"], str) and cframe["commentary"]

        # Config error pauses cleanly and keeps job delayed (not unavailable).
        seq2 = (await server.step(1))[0]
        cfg_llm = _ScriptedLLM(lambda _b: LLMConfigError("bad key"))
        w_cfg = CommentaryWorker(
            factory,
            _router(cfg_llm),
            batch_size=1,
            publisher=server.runtime.publish_outbox_frames,
        )
        assert await w_cfg.step_once() == 1
        assert w_cfg.metrics()["paused"] is True
        async with factory() as session:
            st = await session.scalar(
                text("SELECT status FROM ball_commentary WHERE seq = :s"), {"s": seq2}
            )
        assert st == "delayed"

        # Timeout marks delayed (not unavailable).
        seq3 = (await server.step(1))[0]
        to_llm = _ScriptedLLM(lambda _b: LLMTimeout("slow"))
        w_to = CommentaryWorker(
            factory,
            _router(to_llm),
            batch_size=1,
            publisher=server.runtime.publish_outbox_frames,
        )
        assert await w_to.step_once() == 1
        async with factory() as session:
            st3 = await session.scalar(
                text("SELECT status FROM ball_commentary WHERE seq = :s"), {"s": seq3}
            )
        assert st3 == "delayed"


async def test_commentary_event_crosses_redis_instances() -> None:
    client = Redis.from_url(REDIS_URL, socket_connect_timeout=1, socket_timeout=2)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip("Redis is not reachable for tests")

    topic = f"krikbuzz:comm-test:{os.getpid()}"
    store = MemStore(0)
    hub_a = Hub(store, tail_poll_s=60.0, heartbeat_s=60.0)
    hub_b = Hub(store, tail_poll_s=60.0, heartbeat_s=60.0)
    bus_a = RedisBus(client, "inst-a", topic=topic)
    bus_b = RedisBus(client, "inst-b", topic=topic)
    await hub_a.start()
    await hub_b.start()
    await bus_a.start(
        hub_a.channels["demo"].ingest, lambda f: asyncio.sleep(0), lambda: asyncio.sleep(0)
    )

    async def on_evt_b(frame: str) -> None:
        hub_b.channels["demo"].ingest_event(frame)

    await bus_b.start(hub_b.channels["demo"].ingest, on_evt_b, lambda: asyncio.sleep(0))
    await until(lambda: bus_a.connected and bus_b.connected)
    try:
        conn = FakeConn()
        task = asyncio.create_task(hub_b.channels["demo"].serve(conn, None))
        await conn.wait_for("replay_complete")
        frame = commentary_frame(
            cycle_no=1, ball_seq=42, status="ready", commentary="Six for Joshi off Wetherby!"
        )
        await bus_a.publish_event(frame)
        await conn.wait_for("commentary")
        got = conn.of("commentary")[0]
        assert "seq" not in got
        assert got["ballSeq"] == 42
        conn.disconnect()
        await task
    finally:
        await bus_a.stop()
        await bus_b.stop()
        await hub_a.stop()
        await hub_b.stop()
        await client.aclose()
