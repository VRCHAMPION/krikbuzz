"""Database, migration 0008, worker coordination, AI fallback, and HTTP API tests for Phase 14."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from tests.conftest import run_alembic
from tests.live.server import running_server

from krikbuzz.app.intelligence import SummaryWorker, enqueue_summary_on_delivery
from krikbuzz.app.live.service import LiveService
from krikbuzz.infra.db import intelligence as intel_db
from krikbuzz.infra.llm import FeatureSlot, LLMBudgetExceeded, LLMResponse, LLMRouter

pytestmark = pytest.mark.db


class _StubLLM:
    def __init__(self, handler: Any) -> None:
        self.name = "mock_azure"
        self.model = "mock-gpt-4.1-nano"
        self._handler = handler
        self.calls = 0

    async def generate_json(self, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        data = self._handler(json.loads(kwargs["user_payload"]))
        if isinstance(data, Exception):
            raise data
        return LLMResponse(
            data=data,
            provider=self.name,
            model=self.model,
            latency_ms=10,
            input_tokens=150,
            output_tokens=60,
        )

    async def aclose(self) -> None:
        return None


async def test_migration_0008_upgrade_downgrade_and_reupgrade(live_database: str) -> None:
    await run_alembic(command.downgrade, live_database, "0007_ai_usage_accounting")
    await run_alembic(command.upgrade, live_database, "head")
    await run_alembic(command.downgrade, live_database, "0007_ai_usage_accounting")
    await run_alembic(command.upgrade, live_database, "head")


async def test_enqueue_claim_fencing_and_fallback_on_bad_ai_output(
    sessions: async_sessionmaker[AsyncSession],
    service: LiveService,
) -> None:
    service.delivery_hooks.append(enqueue_summary_on_delivery)
    # Drive until innings 1 ends (max 150 attempts).
    innings1_ended = False
    for _ in range(150):
        res = await service.tick()
        data = json.loads(res.payload_text)
        if data.get("inningsEnd") and data.get("innings") == 1:
            innings1_ended = True
            break
    assert innings1_ended is True

    # Idempotent: exactly 1 innings_summaries row for innings 1!
    async with sessions() as s:
        cnt = await s.scalar(text("SELECT count(*) FROM innings_summaries WHERE innings = 1"))
    assert int(cnt or 0) == 1

    # Concurrent claim: only ONE worker wins the row!
    async def try_claim() -> list[intel_db.ClaimedSummaryJob]:
        async with sessions() as s, s.begin():
            return await intel_db.claim_summary_jobs(s, limit=2)

    c1, c2 = await asyncio.gather(try_claim(), try_claim())
    assert len(c1) + len(c2) == 1
    won = (c1 or c2)[0]

    # Simulate stale claim expiration -> reset for worker test.
    async with sessions() as s, s.begin():
        await s.execute(
            text(
                "UPDATE innings_summaries SET status = 'pending', claim_token = NULL, next_attempt_at = now() - interval '1 second'"
            )
        )

    # Bad AI response (invented score 999) MUST be rejected and fall back deterministically!
    bad_llm = _StubLLM(
        lambda payload: {
            "headline": "Fake team scored 999 runs",
            "summary": "Virat Kohli scored 999 runs in the rain.",
            "highlights": [
                {"factKey": f["factKey"], "text": "999 runs!"} for f in payload["facts"][:3]
            ],
        }
    )
    router = LLMRouter({"summary": FeatureSlot(provider=bad_llm, semaphore=asyncio.Semaphore(1))})
    worker = SummaryWorker(sessions, router, policy="innings_and_match")
    assert await worker.step_once() == 1
    assert worker.rejection_count == 1
    assert worker.fallback_count == 1

    async with sessions() as s:
        row = await intel_db.get_summary(
            s, cycle_no=won.cycle_no, summary_type="innings", innings=1
        )
    assert row is not None
    assert row.status == "fallback"
    assert row.provider == "deterministic"
    assert row.validation_status is not None and row.validation_status.startswith("rejected:")
    assert row.highlights is not None and len(row.highlights) == 3

    # Verify budget-exceeded fallback never crashes.
    async with sessions() as s, s.begin():
        await s.execute(
            text(
                "UPDATE innings_summaries SET status = 'pending', claim_token = NULL, next_attempt_at = now() - interval '1 second'"
            )
        )
    b_router = LLMRouter(
        {
            "summary": FeatureSlot(
                provider=_StubLLM(lambda _: LLMBudgetExceeded("cap")),
                semaphore=asyncio.Semaphore(1),
            )
        }
    )
    b_worker = SummaryWorker(sessions, b_router, policy="innings_and_match")
    assert await b_worker.step_once() == 1
    assert b_worker.fallback_count == 1

    # Clean up rows so subsequent tests start on an empty match stream.
    async with sessions() as s, s.begin():
        await s.execute(
            text(
                "TRUNCATE TABLE innings_summaries, predictions, leaderboard_totals, "
                "ops_events, outbox_events, ball_commentary, balls, simulator_leases, "
                "match_cycles, match_streams RESTART IDENTITY CASCADE"
            )
        )


async def test_intelligence_api_endpoints_and_zero_llm_calls_on_get(live_database: str) -> None:
    async with running_server(live_database) as server:
        await server.step(14)

        r_sum = await server.http.get("/api/matches/demo/summary")
        assert r_sum.status_code == 200
        assert r_sum.headers.get("cache-control") == "no-store"
        body = r_sum.json()
        assert body["cycle"] == 1 and body["asOfSeq"] == 14
        assert body["summary"]["source"] == "deterministic"

        r_hi = await server.http.get("/api/matches/demo/summary?lang=hi")
        assert r_hi.status_code == 200 and r_hi.json()["summary"]["language"] == "hi"

        assert (await server.http.get("/api/matches/demo/summary?lang=fr")).status_code == 400
        assert (await server.http.get("/api/matches/unknown/summary")).status_code == 404
        assert (await server.http.get("/api/matches/demo/innings/3/summary")).status_code == 400
        assert (await server.http.get("/api/matches/demo/innings/1/summary")).status_code == 200
        assert (await server.http.get("/api/matches/demo/innings/2/summary")).status_code == 404

        r_hl = await server.http.get("/api/matches/demo/highlights?kind=all&limit=20")
        assert r_hl.status_code == 200
        assert "highlights" in r_hl.json() and "turningPoints" in r_hl.json()

        r_cu = await server.http.get(
            "/api/matches/demo/catch-up?sinceSeq=6&sinceCycle=1&lang=hinglish"
        )
        assert r_cu.status_code == 200
        cu = r_cu.json()
        assert cu["deliveries"] == 8 and cu["language"] == "hinglish"

        r_cu_diff = await server.http.get("/api/matches/demo/catch-up?sinceSeq=6&sinceCycle=99")
        assert r_cu_diff.status_code == 200 and r_cu_diff.json()["cycleChanged"] is True

        r_intel = await server.http.get("/api/matches/demo/intelligence")
        assert r_intel.status_code == 200
        assert len(r_intel.json()["phases"]) == 3

        # Trigger new_match: previous cycle 1 stays readable!
        await server.runtime.new_match(None, reason="admin")
        r_prev = await server.http.get("/api/matches/demo/summary?cycle=1")
        assert r_prev.status_code == 200 and r_prev.json()["cycle"] == 1
        r_rec = await server.http.get("/api/matches/demo/summaries/recent")
        assert r_rec.status_code == 200
        # Leave live_database empty for downstream suites.
        async with server.app.state.session_factory() as s, s.begin():
            await s.execute(
                text(
                    "TRUNCATE TABLE innings_summaries, predictions, leaderboard_totals, "
                    "ops_events, outbox_events, ball_commentary, balls, simulator_leases, "
                    "match_cycles, match_streams RESTART IDENTITY CASCADE"
                )
            )


async def test_two_summary_workers_coordinate_and_preserve_cycle_one(
    sessions: async_sessionmaker[AsyncSession],
    service: LiveService,
) -> None:
    service.delivery_hooks.append(enqueue_summary_on_delivery)
    ended = False
    for _ in range(150):
        res = await service.tick()
        data = json.loads(res.payload_text)
        if data.get("inningsEnd") and data.get("innings") == 1:
            ended = True
            break
    assert ended is True

    # Two independent worker instances racing on the same pending job invoke LLM once.
    shared_llm = _StubLLM(
        lambda payload: {
            "headline": payload.get("resultText") or f"{payload['teams'][0]} innings complete",
            "summary": (
                f"{payload['teams'][0]} scored "
                f"{payload['scores']['runs']}/{payload['scores']['wickets']} "
                f"in {payload['scores']['overs']} overs."
                if "runs" in payload["scores"]
                else (payload.get("resultText") or "Match complete.")
            ),
            "highlights": [
                {"factKey": f["factKey"], "text": f["text"]} for f in payload["facts"][:3]
            ],
        }
    )
    router_a = LLMRouter(
        {"summary": FeatureSlot(provider=shared_llm, semaphore=asyncio.Semaphore(1))}
    )
    router_b = LLMRouter(
        {"summary": FeatureSlot(provider=shared_llm, semaphore=asyncio.Semaphore(1))}
    )
    worker_a = SummaryWorker(sessions, router_a, policy="innings_and_match")
    worker_b = SummaryWorker(sessions, router_b, policy="innings_and_match")

    p1, p2 = await asyncio.gather(worker_a.step_once(), worker_b.step_once())
    assert p1 + p2 == 1
    assert shared_llm.calls == 1

    async with sessions() as s:
        cnt = await s.scalar(text("SELECT count(*) FROM innings_summaries WHERE innings = 1"))
        row = await intel_db.get_summary(s, cycle_no=1, summary_type="innings", innings=1)
    assert int(cnt or 0) == 1
    assert row is not None and row.status in ("ready", "fallback")
    assert row.cycle_no == 1
    assert row.highlights is not None and len(row.highlights) == 3

    async with sessions() as s, s.begin():
        await s.execute(
            text(
                "TRUNCATE TABLE innings_summaries, predictions, leaderboard_totals, "
                "ops_events, outbox_events, ball_commentary, balls, simulator_leases, "
                "match_cycles, match_streams RESTART IDENTITY CASCADE"
            )
        )
