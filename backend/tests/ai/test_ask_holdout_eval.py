"""Ask the Match holdout evaluation regression gates and budget/circuit fallback checks."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from krikbuzz.ai_eval.ask_eval import evaluate_ask, load_ask_dataset
from krikbuzz.app.ask.service import AskService
from krikbuzz.app.ratelimit import RateLimiter
from krikbuzz.infra.llm import FeatureSlot, LLMBudgetExceeded, LLMCircuitOpen, LLMRouter

AI_DIR = Path(__file__).parent


async def test_ask_datasets_meet_grounding_and_refusal_gates() -> None:
    r85 = await evaluate_ask(
        load_ask_dataset(AI_DIR / "ask_dataset.json"), None, use_fallback_only=True
    )
    assert r85["intentAccuracy"] == 1.0
    assert r85["entityAccuracy"] == 1.0
    assert r85["correctRefusalRate"] == 1.0
    assert r85["unsupportedAccepted"] == 0

    r24 = await evaluate_ask(
        load_ask_dataset(AI_DIR / "ask_holdout_dataset.json"), None, use_fallback_only=True
    )
    assert r24["intentAccuracy"] >= 0.70
    assert r24["correctRefusalRate"] == 1.0
    assert r24["unsupportedAccepted"] == 0

    r250 = await evaluate_ask(
        load_ask_dataset(AI_DIR / "ask_holdout_200.json"), None, use_fallback_only=True
    )
    assert r250["totalCases"] >= 200
    assert r250["intentAccuracy"] >= 0.95
    assert r250["entityAccuracy"] == 1.0
    assert r250["correctRefusalRate"] == 1.0
    assert r250["unsupportedAccepted"] == 0

    r_v3 = await evaluate_ask(
        load_ask_dataset(AI_DIR / "ask_fix_v3_eval.json"), None, use_fallback_only=True
    )
    assert r_v3["totalCases"] >= 100
    assert r_v3["intentAccuracy"] >= 0.98
    assert r_v3["correctRefusalRate"] == 1.0
    assert r_v3["unsupportedAccepted"] == 0
    assert r_v3["incorrectRefusals"] == 0


class _DummyLimiter(RateLimiter):
    def __init__(self) -> None:
        pass

    async def hit_all(self, *_args: Any, **_kwargs: Any) -> None:
        return None


async def test_ask_service_metrics_and_router_resilience_types() -> None:
    class _RaiseProv:
        name = "azure_openai"
        model = "gpt-4.1-nano"

        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def generate_json(self, **_: Any) -> Any:
            raise self._exc

        async def aclose(self) -> None:
            return None

    for exc in (LLMCircuitOpen("open"), LLMBudgetExceeded("cap")):
        router = LLMRouter(
            {"ask": FeatureSlot(provider=_RaiseProv(exc), semaphore=asyncio.Semaphore(1))}
        )
        svc = AskService(None, _DummyLimiter(), router)  # type: ignore[arg-type]
        m = svc.metrics()
        assert m["enabled"] is True
        assert m["fallbackCount"] == 0
        await router.aclose()
