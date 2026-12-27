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

from krikbuzz.app.ai import AIBudgetGuard, BudgetPolicy
from krikbuzz.app.commentary import CommentaryWorker
from krikbuzz.app.commentary.worker import commentary_frame
from krikbuzz.app.live.bus import RedisBus
from krikbuzz.app.live.hub import Hub
from krikbuzz.cli import repair_commentary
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
        bowler_last = str(fact.get("bowl", fact.get("bw", fact.get("bowler", "")))).split()[-1]
        batter_last = str(fact.get("bat", fact.get("b", fact.get("batter", "")))).split()[-1]
        seq = fact.get("s", fact.get("seq"))
        wicket = fact.get("w", fact.get("wicket"))
        ex_raw = fact.get("ex")
        extra_type = ex_raw.split(":")[0] if isinstance(ex_raw, str) else fact.get("extraType")
        boundary = fact.get("bd", fact.get("boundary"))
        total_runs = fact.get("t", fact.get("totalRuns", 0))
        if wicket is not None:
            kind = wicket["kind"] if isinstance(wicket, dict) else wicket
            line = f"Wicket ({kind})! {batter_last} is dismissed."
        elif extra_type == "wide":
            line = f"A wide from {bowler_last} adds an extra run."
        elif extra_type == "no_ball":
            line = f"No-ball from {bowler_last}, free hit coming up."
        elif boundary == 6:
            line = f"Six for {batter_last} off {bowler_last}!"
        elif boundary == 4:
            line = f"Four for {batter_last} off {bowler_last}!"
        elif total_runs == 0:
            line = f"{bowler_last} keeps {batter_last} scoreless."
        else:
            line = f"{batter_last} adds {total_runs} to the total."
        items.append({"s": seq, "c": line})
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
        assert {int(x["s"]) for x in llm.calls[0]} == set(seqs)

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

        # Invalid output at max_permanent_failures=1 falls back to grounded deterministic text.
        bad_llm = _ScriptedLLM(
            lambda b: {"items": [{"s": b[0]["s"], "c": "Cover drive at Wankhede!"}]}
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
                    text(
                        "SELECT status, permanent_failures, provider, model, text, last_error "
                        "FROM ball_commentary WHERE seq = :s"
                    ),
                    {"s": s_temp},
                )
            ).one()
        assert row2.status == "ready"
        assert row2.permanent_failures == 1
        assert row2.provider == "deterministic"
        assert row2.model == "validation_fallback"
        assert row2.last_error == "validation:unsupported_description"
        assert "cover drive" not in row2.text.lower()
        assert "wankhede" not in row2.text.lower()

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


async def test_validation_failure_retries_once_then_falls_back_with_accounting(
    live_database: str,
) -> None:
    async with running_server(live_database) as server:
        factory = server.app.state.session_factory
        budget = AIBudgetGuard(factory, BudgetPolicy(enabled=True))
        async with server.connect("matchId=demo&since=0") as ws:
            await collect(ws, "replay_complete")
            seq = (await server.step(1))[0]
            await collect(ws, "ball")

            bad_llm = _ScriptedLLM(
                lambda b: {"items": [{"s": b[0]["s"], "c": "Cracking cover drive at Wankhede!"}]}
            )
            worker = CommentaryWorker(
                factory,
                _router(bad_llm),
                batch_size=1,
                max_permanent_failures=5,
                budget_guard=budget,
                publisher=server.runtime.publish_outbox_frames,
            )

            # Attempt 1: rejected -> retried once (delayed, permanent_failures=1, no text leaked).
            assert await worker.step_once(force_flush=True) == 1
            async with factory() as session:
                r1 = (
                    await session.execute(
                        text(
                            "SELECT status, permanent_failures, text, last_error "
                            "FROM ball_commentary WHERE seq = :s"
                        ),
                        {"s": seq},
                    )
                ).one()
            assert r1.status == "delayed"
            assert r1.permanent_failures == 1
            assert r1.text is None
            assert r1.last_error == "validation:unsupported_description"
            assert worker.validation_rejections == 1
            assert worker.fallback_count == 0

            # Stale claim token cannot write validation fallback.
            async with factory() as session, session.begin():
                import uuid

                stale = await commentary_db.mark_validation_fallback(
                    session,
                    seq=seq,
                    claim_token=uuid.uuid4(),
                    commentary_text="Should never persist.",
                    latency_ms=10,
                    error_code="validation:unsupported_description",
                    outbox_frame=commentary_frame(
                        cycle_no=1,
                        ball_seq=seq,
                        status="ready",
                        commentary="Should never persist.",
                    ),
                )
            assert stale is None

            # Make retry immediately due -> Attempt 2 fails -> deterministic validation_fallback.
            async with factory() as session, session.begin():
                await session.execute(
                    text(
                        "UPDATE ball_commentary SET next_attempt_at = clock_timestamp() WHERE seq = :s"
                    ),
                    {"s": seq},
                )
            assert await worker.step_once(force_flush=True) == 1
            assert len(bad_llm.calls) == 2

            async with factory() as session:
                r2 = (
                    await session.execute(
                        text(
                            "SELECT status, permanent_failures, provider, model, text, last_error "
                            "FROM ball_commentary WHERE seq = :s"
                        ),
                        {"s": seq},
                    )
                ).one()
                fb_count = await session.scalar(
                    text(
                        "SELECT fallback_count FROM ai_usage_daily "
                        "WHERE feature = 'commentary' AND provider = 'deterministic' "
                        "AND deployment = 'validation_fallback'"
                    )
                )
            assert r2.status == "ready"
            assert r2.permanent_failures == 2
            assert r2.provider == "deterministic"
            assert r2.model == "validation_fallback"
            assert r2.last_error == "validation:unsupported_description"
            assert isinstance(r2.text, str) and r2.text
            assert "cover drive" not in r2.text.lower()
            assert "wankhede" not in r2.text.lower()
            assert fb_count == 1
            assert worker.validation_rejections == 2
            assert worker.fallback_count == 1

            # WebSocket received the ready fallback frame with ballSeq and no top-level seq.
            frames = await collect(ws, "commentary")
            cframe = next(f for f in frames if f["type"] == "commentary" and f["ballSeq"] == seq)
            assert "seq" not in cframe
            assert cframe["status"] == "ready"
            assert cframe["commentary"] == r2.text


async def test_priority_mode_publishes_routine_immediately_and_batches_ai(
    live_database: str,
) -> None:
    async with running_server(live_database) as server:
        factory = server.app.state.session_factory
        # Isolate from leftover delayed/pending jobs created by earlier tests sharing live_database.
        async with factory() as session, session.begin():
            await session.execute(
                text(
                    "UPDATE ball_commentary SET status = 'ready', text = COALESCE(text, 'prior.') "
                    "WHERE status <> 'ready'"
                )
            )
        seqs = await server.step(3)
        s_old, s_ai, s_routine = seqs[0], seqs[1], seqs[2]

        # Make payloads deterministic: one old historical job, one live wicket (AI), one live dot (routine).
        async with factory() as session, session.begin():
            row_old = json.loads(
                str(
                    await session.scalar(
                        text("SELECT payload::text FROM balls WHERE seq = :s"), {"s": s_old}
                    )
                )
            )
            row_old.update(
                {
                    "wicket": None,
                    "boundary": None,
                    "inningsEnd": None,
                    "result": None,
                    "target": None,
                    "legalBallsInOver": 1,
                    "totalRuns": 0,
                    "runsOffBat": 0,
                }
            )
            await session.execute(
                text(
                    "UPDATE balls SET created_at = clock_timestamp() - interval '120 seconds', "
                    "payload = CAST(:p AS json) WHERE seq = :s"
                ),
                {"s": s_old, "p": json.dumps(row_old)},
            )

            row_ai = json.loads(
                str(
                    await session.scalar(
                        text("SELECT payload::text FROM balls WHERE seq = :s"), {"s": s_ai}
                    )
                )
            )
            row_ai.update({"boundary": 6, "runsOffBat": 6, "totalRuns": 6, "legalBallsInOver": 2})
            await session.execute(
                text("UPDATE balls SET payload = CAST(:p AS json) WHERE seq = :s"),
                {"s": s_ai, "p": json.dumps(row_ai)},
            )

            row_rt = json.loads(
                str(
                    await session.scalar(
                        text("SELECT payload::text FROM balls WHERE seq = :s"), {"s": s_routine}
                    )
                )
            )
            row_rt.update(
                {
                    "wicket": None,
                    "boundary": None,
                    "inningsEnd": None,
                    "result": None,
                    "target": None,
                    "legalBallsInOver": 3,
                    "totalRuns": 0,
                    "runsOffBat": 0,
                }
            )
            await session.execute(
                text("UPDATE balls SET payload = CAST(:p AS json) WHERE seq = :s"),
                {"s": s_routine, "p": json.dumps(row_rt)},
            )

        llm = _ScriptedLLM(_valid_batch)
        worker = CommentaryWorker(
            factory,
            _router(llm),
            batch_size=4,
            max_wait_s=9.0,
            min_spacing_s=60.0,
            mode="priority",
            publisher=server.runtime.publish_outbox_frames,
        )
        # Simulate a recent AI call so spacing_ok is False right now.
        worker._last_request_at = __import__("time").monotonic()

        # Routine live ball publishes IMMEDIATELY despite batch_size=4, max_wait_s=9.0, and spacing!
        assert await worker.step_once() == 1
        assert len(llm.calls) == 0
        async with factory() as session:
            rt_row = (
                await session.execute(
                    text("SELECT status, provider, model FROM ball_commentary WHERE seq = :s"),
                    {"s": s_routine},
                )
            ).one()
            ai_status = await session.scalar(
                text("SELECT status FROM ball_commentary WHERE seq = :s"), {"s": s_ai}
            )
            old_status = await session.scalar(
                text("SELECT status FROM ball_commentary WHERE seq = :s"), {"s": s_old}
            )
        assert rt_row.status == "ready"
        assert rt_row.provider == "deterministic"
        assert rt_row.model == "priority_template"
        assert ai_status == "pending"
        assert old_status == "pending"

        # Next tick holds live AI ball waiting for batch window and does NOT touch historical job.
        worker._last_request_at = 0.0
        assert await worker.step_once() == 0
        assert len(llm.calls) == 0
        async with factory() as session:
            old_status2 = await session.scalar(
                text("SELECT status FROM ball_commentary WHERE seq = :s"), {"s": s_old}
            )
        assert old_status2 == "pending"

        # Flushing sends ONLY the high-impact live AI delivery (not historical recovery).
        assert await worker.step_once(force_flush=True) == 1
        assert len(llm.calls) == 1
        assert [int(x["s"]) for x in llm.calls[0]] == [s_ai]


async def test_cli_repair_commentary_dry_run_apply_and_idempotent(
    live_database: str, capsys: pytest.CaptureFixture[str]
) -> None:
    from tests.conftest import make_settings

    async with running_server(live_database) as server:
        factory = server.app.state.session_factory
        async with factory() as session, session.begin():
            await session.execute(
                text(
                    "UPDATE ball_commentary SET status = 'ready', text = COALESCE(text, 'prior.') "
                    "WHERE status = 'unavailable'"
                )
            )
        s_val, s_other, s_ready = await server.step(3)
        async with factory() as session, session.begin():
            await session.execute(
                text(
                    "UPDATE ball_commentary SET status = 'unavailable', permanent_failures = 5, "
                    "last_error = 'validation:unsupported_description' WHERE seq = :s"
                ),
                {"s": s_val},
            )
            await session.execute(
                text(
                    "UPDATE ball_commentary SET status = 'unavailable', permanent_failures = 5, "
                    "last_error = 'LLMMalformedResponse' WHERE seq = :s"
                ),
                {"s": s_other},
            )
            await session.execute(
                text(
                    "UPDATE ball_commentary SET status = 'ready', text = 'Already done.', "
                    "provider = 'azure_openai', model = 'gpt-oss-120b' WHERE seq = :s"
                ),
                {"s": s_ready},
            )
            outbox_before = int(
                await session.scalar(text("SELECT COUNT(*) FROM outbox_events")) or 0
            )

        settings = make_settings(database_url=live_database)

        # Dry run reports candidate without mutating DB or outbox.
        assert await repair_commentary(settings, dry_run=True, limit=100) == 0
        dry_out = json.loads(capsys.readouterr().out)
        assert dry_out["dryRun"] is True
        assert dry_out["matched"] == 1
        assert dry_out["repaired"] == 0
        assert dry_out["items"][0]["seq"] == s_val

        async with factory() as session:
            st_dry = await session.scalar(
                text("SELECT status FROM ball_commentary WHERE seq = :s"), {"s": s_val}
            )
            ob_dry = int(await session.scalar(text("SELECT COUNT(*) FROM outbox_events")) or 0)
        assert st_dry == "unavailable"
        assert ob_dry == outbox_before

        # Apply repairs only the validation-unavailable row and emits one outbox frame.
        assert await repair_commentary(settings, dry_run=False, limit=100) == 0
        apply_out = json.loads(capsys.readouterr().out)
        assert apply_out["dryRun"] is False
        assert apply_out["matched"] == 1
        assert apply_out["repaired"] == 1

        async with factory() as session:
            repaired_row = (
                await session.execute(
                    text(
                        "SELECT status, provider, model, text, last_error "
                        "FROM ball_commentary WHERE seq = :s"
                    ),
                    {"s": s_val},
                )
            ).one()
            other_st = await session.scalar(
                text("SELECT status FROM ball_commentary WHERE seq = :s"), {"s": s_other}
            )
            ready_txt = await session.scalar(
                text("SELECT text FROM ball_commentary WHERE seq = :s"), {"s": s_ready}
            )
            ob_after = int(await session.scalar(text("SELECT COUNT(*) FROM outbox_events")) or 0)
        assert repaired_row.status == "ready"
        assert repaired_row.provider == "deterministic"
        assert repaired_row.model == "validation_fallback"
        assert repaired_row.last_error == "validation:unsupported_description"
        assert isinstance(repaired_row.text, str) and repaired_row.text
        assert other_st == "unavailable"
        assert ready_txt == "Already done."
        assert ob_after == outbox_before + 1

        # Re-running is strictly idempotent: zero matches, zero duplicate outbox frames.
        assert await repair_commentary(settings, dry_run=False, limit=100) == 0
        rerun_out = json.loads(capsys.readouterr().out)
        assert rerun_out["matched"] == 0
        assert rerun_out["repaired"] == 0
        async with factory() as session:
            ob_final = int(await session.scalar(text("SELECT COUNT(*) FROM outbox_events")) or 0)
        assert ob_final == ob_after


async def test_malformed_response_bounded_retry_fallback_content_filter_and_claims(
    live_database: str,
) -> None:
    import uuid

    from krikbuzz.infra.llm import LLMMalformedResponse

    async with running_server(live_database) as server:
        factory = server.app.state.session_factory
        budget = AIBudgetGuard(factory, BudgetPolicy(enabled=True))
        async with server.connect("matchId=demo&since=0") as ws:
            await collect(ws, "replay_complete")
            # Clear leftover rows from prior tests sharing live_database and snapshot fallback counter.
            async with factory() as session, session.begin():
                await session.execute(
                    text(
                        "UPDATE ball_commentary SET status = 'ready', text = COALESCE(text, 'ok.') "
                        "WHERE status <> 'ready'"
                    )
                )
                fb_before = int(
                    await session.scalar(
                        text(
                            "SELECT COALESCE(fallback_count, 0) FROM ai_usage_daily "
                            "WHERE feature = 'commentary' AND provider = 'deterministic' "
                            "AND deployment = 'validation_fallback'"
                        )
                    )
                    or 0
                )

            # 1) Multi-item batch with malformed JSON retries once, then falls back cleanly.
            seqs_multi = await server.step(2)
            await collect(ws, "ball")
            mal_llm = _ScriptedLLM(lambda _b: LLMMalformedResponse("bad json"))
            worker = CommentaryWorker(
                factory,
                _router(mal_llm),
                batch_size=2,
                max_permanent_failures=5,
                budget_guard=budget,
                publisher=server.runtime.publish_outbox_frames,
            )
            assert await worker.step_once(force_flush=True) == 2
            async with factory() as session:
                rows1 = (
                    await session.execute(
                        text(
                            "SELECT seq, status, permanent_failures, text, last_error "
                            "FROM ball_commentary WHERE seq = ANY(:seqs) ORDER BY seq"
                        ),
                        {"seqs": seqs_multi},
                    )
                ).all()
            assert all(
                r.status == "delayed"
                and r.permanent_failures == 1
                and r.text is None
                and r.last_error == "LLMMalformedResponse"
                for r in rows1
            )

            # Stale claim token cannot overwrite delayed/fallback state.
            async with factory() as session, session.begin():
                stale = await commentary_db.mark_validation_fallback(
                    session,
                    seq=seqs_multi[0],
                    claim_token=uuid.uuid4(),
                    commentary_text="Must not persist.",
                    latency_ms=0,
                    error_code="LLMMalformedResponse",
                    outbox_frame=commentary_frame(
                        cycle_no=1,
                        ball_seq=seqs_multi[0],
                        status="ready",
                        commentary="Must not persist.",
                    ),
                )
            assert stale is None

            # Make retry due -> second malformed response writes grounded deterministic fallback.
            async with factory() as session, session.begin():
                await session.execute(
                    text(
                        "UPDATE ball_commentary SET next_attempt_at = clock_timestamp() "
                        "WHERE seq = ANY(:seqs)"
                    ),
                    {"seqs": seqs_multi},
                )
            assert await worker.step_once(force_flush=True) == 2
            async with factory() as session:
                rows2 = (
                    await session.execute(
                        text(
                            "SELECT seq, status, permanent_failures, provider, model, text, last_error "
                            "FROM ball_commentary WHERE seq = ANY(:seqs) ORDER BY seq"
                        ),
                        {"seqs": seqs_multi},
                    )
                ).all()
                fb_multi = await session.scalar(
                    text(
                        "SELECT fallback_count FROM ai_usage_daily "
                        "WHERE feature = 'commentary' AND provider = 'deterministic' "
                        "AND deployment = 'validation_fallback'"
                    )
                )
            assert all(
                r.status == "ready"
                and r.permanent_failures == 2
                and r.provider == "deterministic"
                and r.model == "validation_fallback"
                and r.last_error == "LLMMalformedResponse"
                and isinstance(r.text, str)
                and bool(r.text)
                for r in rows2
            )
            assert fb_multi == fb_before + 2
            assert worker.fallback_count == 2

            # 2) Single-item content_filtered response falls back IMMEDIATELY (no wasted retry).
            seq_cf = (await server.step(1))[0]
            cf_llm = _ScriptedLLM(lambda _b: LLMMalformedResponse("blocked", content_filtered=True))
            w_cf = CommentaryWorker(
                factory,
                _router(cf_llm),
                batch_size=1,
                max_permanent_failures=5,
                budget_guard=budget,
                publisher=server.runtime.publish_outbox_frames,
            )
            assert await w_cf.step_once(force_flush=True) == 1
            assert len(cf_llm.calls) == 1
            async with factory() as session:
                rcf = (
                    await session.execute(
                        text(
                            "SELECT status, provider, model, text, last_error "
                            "FROM ball_commentary WHERE seq = :s"
                        ),
                        {"s": seq_cf},
                    )
                ).one()
                fb_total = await session.scalar(
                    text(
                        "SELECT fallback_count FROM ai_usage_daily "
                        "WHERE feature = 'commentary' AND provider = 'deterministic' "
                        "AND deployment = 'validation_fallback'"
                    )
                )
            assert rcf.status == "ready"
            assert rcf.provider == "deterministic"
            assert rcf.model == "validation_fallback"
            assert rcf.last_error == "malformed:content_filter"
            assert isinstance(rcf.text, str) and rcf.text
            assert fb_total == fb_before + 3

            c_cf: dict[str, Any] | None = None
            for _ in range(5):
                frames = await collect(ws, "commentary")
                c_cf = next(
                    (f for f in frames if f["type"] == "commentary" and f["ballSeq"] == seq_cf),
                    None,
                )
                if c_cf is not None:
                    break
            assert c_cf is not None
            assert "seq" not in c_cf
            assert c_cf["status"] == "ready"
            assert c_cf["commentary"] == rcf.text
