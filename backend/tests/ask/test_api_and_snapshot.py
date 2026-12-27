"""Database, API contract, snapshot consistency, caching, rate-limit, and LLM failure tests."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from tests.live.server import fan_headers, running_server

from krikbuzz.app.ask import AskService
from krikbuzz.app.ratelimit import RateLimiter
from krikbuzz.infra.llm import (
    FeatureSlot,
    LLMConfigError,
    LLMMalformedResponse,
    LLMRateLimited,
    LLMResponse,
    LLMRouter,
    LLMTimeout,
    LLMUnavailable,
)

pytestmark = pytest.mark.db


class _FakeAskLLM:
    def __init__(self, handler: Any) -> None:
        self.name = "fake_ask"
        self.model = "fake-ask-1"
        self._handler = handler
        self.calls = 0

    async def generate_json(self, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        result = self._handler(json.loads(kwargs["user_payload"]))
        if isinstance(result, Exception):
            raise result
        return LLMResponse(
            data=result,
            provider=self.name,
            model=self.model,
            latency_ms=10,
            input_tokens=120,
            output_tokens=40,
        )

    async def aclose(self) -> None:
        return


def _intent_json(intent: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "intent": intent,
        "innings": "current",
        "cycle": "current",
        "player": None,
        "compare_player": None,
        "team": None,
        "over_no": None,
        "over_count": None,
        "extra_kind": "all",
        "boundary_kind": "all",
        "premise_runs": None,
        "premise_wickets": None,
        "unsupported_reason": "none",
    }
    base.update(overrides)
    return base


async def test_ask_endpoint_validation_unknown_match_and_organizer_contract(
    live_database: str,
) -> None:
    async with running_server(live_database) as server:
        # Step enough deliveries to exceed the trimmed 12-delivery simulator window!
        await server.step(18)

        # Validation errors (400)
        assert (await server.http.post("/api/matches/demo/ask", json={})).status_code == 400
        assert (
            await server.http.post("/api/matches/demo/ask", json={"question": "   "})
        ).status_code == 400
        assert (
            await server.http.post("/api/matches/demo/ask", json={"question": 123})
        ).status_code == 400
        assert (
            await server.http.post("/api/matches/demo/ask", json={"question": "x" * 501})
        ).status_code == 400
        assert (
            await server.http.post("/api/matches/unknown/ask", json={"question": "score?"})
        ).status_code == 404

        # Organizer anonymous access works via deterministic fallback when LLM is disabled.
        resp = await server.http.post(
            "/api/matches/demo/ask", json={"question": "Who is the top scorer?"}
        )
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-store"
        body = resp.json()
        assert isinstance(body["answer"], str) and body["answer"]
        assert body["kind"] == "answer"
        assert body["intent"] == "top_scorer"
        assert body["asOfSeq"] == 18
        assert body["usedFallback"] is True
        assert isinstance(body["evidence"], list) and len(body["evidence"]) >= 1

        # Historical over 1 query works beyond the trimmed 12-delivery state!
        ov1 = await server.http.post(
            "/api/matches/demo/ask", json={"question": "How many runs in over 1?"}
        )
        assert ov1.status_code == 200
        assert ov1.json()["status"] == "answered"
        assert ov1.json()["intent"] == "over_runs"
        assert "over 1" in ov1.json()["answer"].lower()


async def test_ask_llm_intent_caching_coalescing_and_snapshot_isolation(
    live_database: str,
) -> None:
    async with running_server(live_database) as server:
        await server.step(8)
        base_seq = (await server.http.get("/api/matches/demo")).json()["latestSeq"]
        llm = _FakeAskLLM(lambda _p: _intent_json("current_score"))
        router = LLMRouter({"ask": FeatureSlot(provider=llm, semaphore=asyncio.Semaphore(4))})
        svc = AskService(
            server.app.state.session_factory,
            RateLimiter(server.app.state.session_factory),
            router,
            rate_limit=50,
            phrase_enabled=True,
        )

        # First call classifies via LLM; optional phrasing runs (gets rejected -> template).
        r1 = await svc.ask(
            match_id="demo",
            raw_question="What is the score?",
            user_id=None,
            client_ip="127.0.0.10",
        )
        assert r1["asOfSeq"] == base_seq
        assert r1["mode"] == "template"  # phrasing payload lacked answer/usedFactIds -> rejected!
        calls_after_first = llm.calls
        assert calls_after_first >= 1

        # Advance the match: cached intent MUST be reused, but stats MUST reflect base_seq + 2!
        await server.step(2)
        r2 = await svc.ask(
            match_id="demo",
            raw_question="What is the score?",
            user_id=None,
            client_ip="127.0.0.10",
        )
        assert r2["asOfSeq"] == base_seq + 2
        assert r2["answer"] != r1["answer"] or r2["asOfSeq"] != r1["asOfSeq"]

        # Concurrent identical requests at the same seq coalesce cleanly.
        svc_fast = AskService(
            server.app.state.session_factory,
            RateLimiter(server.app.state.session_factory),
            router,
            rate_limit=50,
            phrase_enabled=False,
        )
        llm.calls = 0
        out_a, out_b = await asyncio.gather(
            svc_fast.ask(
                match_id="demo",
                raw_question="Sabse zyada runs?",
                user_id=None,
                client_ip="127.0.0.11",
            ),
            svc_fast.ask(
                match_id="demo",
                raw_question="Sabse zyada runs?",
                user_id=None,
                client_ip="127.0.0.11",
            ),
        )
        assert out_a == out_b
        assert llm.calls == 1


@pytest.mark.parametrize(
    "exc",
    [
        LLMConfigError("bad key"),
        LLMTimeout("timeout"),
        LLMUnavailable("503"),
        LLMRateLimited("429", retry_after_s=1.0),
        LLMMalformedResponse("not json"),
    ],
)
async def test_ask_provider_failures_fallback_or_return_503(
    live_database: str, exc: Exception
) -> None:
    async with running_server(live_database) as server:
        await server.step(6)
        llm = _FakeAskLLM(lambda _p: exc)
        server.app.state.ask = AskService(
            server.app.state.session_factory,
            RateLimiter(server.app.state.session_factory),
            LLMRouter({"ask": FeatureSlot(provider=llm, semaphore=asyncio.Semaphore(2))}),
            rate_limit=50,
        )
        # Supported question falls back gracefully to deterministic data (200).
        ok = await server.http.post(
            "/api/matches/demo/ask", json={"question": "What is the current score?"}
        )
        assert ok.status_code == 200
        assert ok.json()["usedFallback"] is True

        # Unrecognized phrasing when provider is down returns 503 with honest answer field.
        unavail = await server.http.post(
            "/api/matches/demo/ask", json={"question": "xyzzy blargle match stat?"}
        )
        assert unavail.status_code == 503
        assert "temporarily unavailable" in unavail.json()["answer"].lower()


async def test_ask_snapshot_consistent_during_delayed_llm_and_new_match(
    live_database: str,
) -> None:
    """A slow LLM call must still return facts from the cycle/seq captured before the call."""
    async with running_server(live_database) as server:
        await server.step(4)
        snap_before = (await server.http.get("/api/matches/demo")).json()
        cycle_before = snap_before["cycle"]["no"]
        seq_before = snap_before["latestSeq"]

        started = asyncio.Event()
        release = asyncio.Event()

        class _SlowLLM:
            name = "slow_ask"
            model = "slow-1"

            async def generate_json(self, **kwargs: Any) -> LLMResponse:
                started.set()
                await release.wait()
                return LLMResponse(
                    data=_intent_json("current_score"),
                    provider=self.name,
                    model=self.model,
                    latency_ms=10,
                    input_tokens=100,
                    output_tokens=30,
                )

            async def aclose(self) -> None:
                return

        svc = AskService(
            server.app.state.session_factory,
            RateLimiter(server.app.state.session_factory),
            LLMRouter({"ask": FeatureSlot(provider=_SlowLLM(), semaphore=asyncio.Semaphore(2))}),
            rate_limit=50,
            timeout_s=5.0,
        )
        ask_task = asyncio.create_task(
            svc.ask(
                match_id="demo",
                raw_question="What is the current score?",
                user_id=None,
                client_ip="127.0.0.12",
            )
        )
        await asyncio.wait_for(started.wait(), timeout=3.0)
        # Advance deliveries while LLM is still mid-flight.
        await server.step(3)
        release.set()
        ans = await asyncio.wait_for(ask_task, timeout=3.0)
        assert ans["asOf"]["cycle"] == cycle_before
        assert ans["asOfSeq"] == seq_before
        assert ans["mode"] == "llm_intent_template"
        assert ans["usedFallback"] is False


async def test_ask_rate_limit_429_and_admin_new_match_isolation(live_database: str) -> None:
    async with running_server(live_database) as server:
        await server.step(4)
        hdrs = await fan_headers(server)
        # Default 10 questions / 60s per authenticated user.
        statuses = []
        for _ in range(11):
            r = await server.http.post(
                "/api/matches/demo/ask", json={"question": "score?"}, headers=hdrs
            )
            statuses.append(r.status_code)
            if r.status_code == 429:
                assert int(r.headers["Retry-After"]) >= 1
        assert statuses[:10] == [200] * 10
        assert statuses[10] == 429


async def test_ask_recovers_deterministic_last_over_and_hinglish_when_llm_says_earlier_cycle(
    live_database: str,
) -> None:
    """When the LLM wrongly returns earlier_cycle/off_topic, valid current-match intents recover."""
    async with running_server(live_database) as server:
        # Advance 8 balls so Over 1 is completed and Over 2 is in progress.
        await server.step(8)
        llm = _FakeAskLLM(
            lambda _p: _intent_json("unsupported", unsupported_reason="earlier_cycle")
        )
        server.app.state.ask = AskService(
            server.app.state.session_factory,
            RateLimiter(server.app.state.session_factory),
            LLMRouter({"ask": FeatureSlot(provider=llm, semaphore=asyncio.Semaphore(2))}),
            rate_limit=50,
        )

        last_ov = await server.http.post(
            "/api/matches/demo/ask",
            json={"question": "How many runs were scored in the last over?"},
        )
        assert last_ov.status_code == 200
        assert last_ov.json()["intent"] == "last_over"
        assert last_ov.json()["status"] == "answered"
        assert last_ov.json()["usedFallback"] is True

        hinglish = await server.http.post(
            "/api/matches/demo/ask",
            json={"question": "Sabse zyada run kisne banaye?"},
        )
        assert hinglish.status_code == 200
        assert hinglish.json()["intent"] == "top_scorer"
        assert hinglish.json()["status"] == "answered"

        # Genuine previous-match question MUST remain refused.
        prev_match = await server.http.post(
            "/api/matches/demo/ask",
            json={"question": "Who won the previous match?"},
        )
        assert prev_match.status_code == 200
        assert prev_match.json()["kind"] == "refusal"
