"""Tests for reusable AI infrastructure, feature isolation, evaluator, smoke test, and Compose config."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from krikbuzz.ai_eval.evaluator import EvalCase, evaluate_moderation, load_dataset
from krikbuzz.ai_eval.smoke import run_smoke_test
from krikbuzz.app.chat.moderation import ModerationService
from krikbuzz.config import Settings
from krikbuzz.infra.llm import (
    FeatureSlot,
    LLMConfigError,
    LLMMalformedResponse,
    LLMRateLimited,
    LLMResponse,
    LLMRouter,
    LLMSaturated,
    LLMTimeout,
    LLMUnavailable,
    OpenAICompatibleProvider,
    build_llm_router,
)

DATASET_PATH = Path(__file__).parent / "moderation_dataset.json"
DUMMY_DB = "postgresql+asyncpg://krikbuzz@127.0.0.1:5432/krikbuzz_test"


def _make_settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, database_url=DUMMY_DB, **overrides)  # type: ignore[arg-type]


# --- configuration & docker forwarding --------------------------------------------------------


def test_ai_config_defaults_overrides_validation_and_redaction() -> None:
    s = _make_settings()
    assert s.ai_provider == "disabled"
    router = build_llm_router(s)
    assert not router.is_configured("moderation")
    assert not router.is_configured("commentary")
    assert router.status_snapshot()["scope"] == "in_memory_process"

    secret = "sk-super-secret-value-never-leak"
    with pytest.raises(ValidationError) as exc:
        _make_settings(ai_provider="openai_compatible", ai_base_url="ftp://bad", ai_api_key=secret)
    assert secret not in str(exc.value)

    s_over = _make_settings(
        ai_provider="openai_compatible",
        ai_model="shared-model",
        ai_api_key=secret,
        ai_moderation_model="mod-model",
        ai_moderation_api_key="sk-mod-only",
        ai_commentary_model="comm-model",
    )
    assert secret not in repr(s_over)
    r_over = build_llm_router(s_over)
    assert r_over.provider_for("moderation") is not None
    assert r_over.provider_for("moderation").model == "mod-model"  # type: ignore[union-attr]
    assert r_over.provider_for("commentary").model == "comm-model"  # type: ignore[union-attr]
    assert r_over.provider_for("ask").model == "shared-model"  # type: ignore[union-attr]
    snap_text = json.dumps(r_over.status_snapshot())
    assert secret not in snap_text
    assert "sk-mod-only" not in snap_text


def test_compose_forwards_ai_environment_variables_without_hardcoded_keys() -> None:
    compose = (Path(__file__).parents[3] / "compose.yaml").read_text(encoding="utf-8")
    for var in (
        "AI_PROVIDER",
        "AI_MODEL",
        "AI_API_KEY",
        "AI_BASE_URL",
        "AI_TIMEOUT_S",
        "AI_MAX_CONCURRENCY",
        "AI_MODERATION_PROVIDER",
        "AI_MODERATION_MODEL",
        "AI_MODERATION_API_KEY",
        "AI_MODERATION_BASE_URL",
        "AI_MODERATION_MAX_TOKENS",
        "AI_COMMENTARY_MODEL",
        "AI_COMMENTARY_BATCH_SIZE",
        "AI_ASK_MODEL",
        "AI_SUMMARY_MODEL",
    ):
        assert f"{var}:" in compose, f"compose.yaml missing {var}"
    assert "sk-" not in compose


# --- provider adapter errors & retry-after ----------------------------------------------------


@pytest.mark.parametrize(
    ("status", "headers", "body", "exc_type"),
    [
        (401, {}, {"error": "unauth"}, LLMConfigError),
        (403, {}, {"error": "forbidden"}, LLMConfigError),
        (404, {}, {"error": "not_found"}, LLMConfigError),
        (429, {"Retry-After": "2"}, {"error": "limit"}, LLMRateLimited),
        (500, {}, {"error": "boom"}, LLMUnavailable),
        (503, {}, {"error": "down"}, LLMUnavailable),
        (200, {}, "not-json", LLMMalformedResponse),
        (200, {}, {"choices": [{"message": {"refusal": "cannot"}}]}, LLMMalformedResponse),
    ],
)
async def test_provider_status_mapping_and_retry_after(
    status: int, headers: dict[str, str], body: Any, exc_type: type[Exception]
) -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        if isinstance(body, dict):
            return httpx.Response(status, headers=headers, json=body)
        return httpx.Response(status, headers=headers, text=str(body))

    p = OpenAICompatibleProvider(
        api_key="sk-test", model="m", transport=httpx.MockTransport(handler)
    )
    try:
        with pytest.raises(exc_type) as exc_info:
            await p.generate_json(
                system_prompt="s",
                user_payload="{}",
                schema={
                    "type": "object",
                    "properties": {},
                    "required": [],
                    "additionalProperties": False,
                },
                schema_name="t",
                max_tokens=32,
                temperature=0.0,
                timeout_s=1.0,
            )
        if status == 429:
            assert isinstance(exc_info.value, LLMRateLimited)
            assert exc_info.value.retry_after_s == 2.0
    finally:
        await p.aclose()


async def test_provider_handles_network_error_missing_usage_and_cancellation() -> None:
    def net_err(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    p_net = OpenAICompatibleProvider(
        api_key="sk-test", model="m", transport=httpx.MockTransport(net_err)
    )
    try:
        with pytest.raises(LLMUnavailable):
            await p_net.generate_json(
                system_prompt="s",
                user_payload="{}",
                schema={
                    "type": "object",
                    "properties": {},
                    "required": [],
                    "additionalProperties": False,
                },
                schema_name="t",
                max_tokens=32,
                temperature=0.0,
                timeout_s=1.0,
            )
    finally:
        await p_net.aclose()

    def ok_no_usage(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"decision":"allow","extra":123}'}}],
                "unknown_field": True,
            },
        )

    p_ok = OpenAICompatibleProvider(
        api_key="sk-test", model="m", transport=httpx.MockTransport(ok_no_usage)
    )
    try:
        resp = await p_ok.generate_json(
            system_prompt="s",
            user_payload="{}",
            schema={
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            schema_name="t",
            max_tokens=32,
            temperature=0.0,
            timeout_s=1.0,
        )
        assert resp.input_tokens is None
        assert resp.output_tokens is None
        assert resp.data["decision"] == "allow"
    finally:
        await p_ok.aclose()

    async def hang(_req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200, json={})

    p_hang = OpenAICompatibleProvider(
        api_key="sk-test", model="m", transport=httpx.MockTransport(hang)
    )
    try:
        task = asyncio.create_task(
            p_hang.generate_json(
                system_prompt="s",
                user_payload="{}",
                schema={
                    "type": "object",
                    "properties": {},
                    "required": [],
                    "additionalProperties": False,
                },
                schema_name="t",
                max_tokens=32,
                temperature=0.0,
                timeout_s=5.0,
            )
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        await p_hang.aclose()


# --- router resilience, feature isolation & accounting ----------------------------------------


class _StubProvider:
    def __init__(
        self, name: str, script: list[LLMResponse | Exception], delay_s: float = 0.0
    ) -> None:
        self.name = name
        self.model = f"{name}-model"
        self._script = list(script)
        self._delay_s = delay_s
        self.calls = 0
        self.closed = False

    async def generate_json(self, **_: Any) -> LLMResponse:
        self.calls += 1
        if self._delay_s:
            await asyncio.sleep(self._delay_s)
        if self._script:
            item = self._script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return LLMResponse(
            data={"decision": "allow", "category": "none", "confidence": 0.9},
            provider=self.name,
            model=self.model,
            latency_ms=10,
            input_tokens=50,
            output_tokens=10,
        )

    async def aclose(self) -> None:
        self.closed = True


async def test_router_retries_transient_never_retries_config_and_isolates_features() -> None:
    slow_comm = _StubProvider("comm", [], delay_s=0.4)
    fast_mod = _StubProvider(
        "mod",
        [
            LLMUnavailable("blip"),
            LLMResponse(
                data={"decision": "allow", "category": "none", "confidence": 0.95},
                provider="mod",
                model="mod-model",
                latency_ms=12,
                input_tokens=100,
                output_tokens=20,
            ),
        ],
    )
    bad_ask = _StubProvider("ask", [LLMConfigError("bad key")])

    router = LLMRouter(
        {
            "commentary": FeatureSlot(
                provider=slow_comm, semaphore=asyncio.Semaphore(1), acquire_timeout_s=0.05
            ),
            "moderation": FeatureSlot(provider=fast_mod, semaphore=asyncio.Semaphore(2)),
            "ask": FeatureSlot(provider=bad_ask, semaphore=asyncio.Semaphore(2)),
        }
    )

    # Saturate commentary semaphore with a slow call.
    t_comm = asyncio.create_task(
        router.generate_json(
            "commentary",
            system_prompt="s",
            user_payload="{}",
            schema={},
            schema_name="c",
            max_tokens=32,
            timeout_s=1.0,
        )
    )
    await asyncio.sleep(0.02)

    # Second commentary call hits LLMSaturated immediately.
    with pytest.raises(LLMSaturated):
        await router.generate_json(
            "commentary",
            system_prompt="s",
            user_payload="{}",
            schema={},
            schema_name="c",
            max_tokens=32,
            timeout_s=0.5,
        )

    # Interactive moderation STILL succeeds cleanly and retries transient 5xx once!
    mod_svc = ModerationService(None, router=router, timeout_s=2.0, max_retries=1)
    dec = await mod_svc.moderate("Great six!")
    assert dec.allowed is True
    assert fast_mod.calls == 2

    # Permanent config error on Ask is NOT retried.
    with pytest.raises(LLMConfigError):
        await router.generate_json(
            "ask",
            system_prompt="s",
            user_payload="{}",
            schema={},
            schema_name="a",
            max_tokens=32,
            max_retries=2,
        )
    assert bad_ask.calls == 1

    await t_comm
    snap = router.status_snapshot()
    assert snap["features"]["moderation"]["usage"]["retries"] == 1
    assert snap["features"]["moderation"]["usage"]["inputTokens"] == 100
    assert snap["features"]["moderation"]["usage"]["outputTokens"] == 20
    assert snap["features"]["ask"]["usage"]["failures"] == 1

    await router.aclose()
    assert slow_comm.closed and fast_mod.closed and bad_ask.closed


# --- dataset, evaluator & smoke test ----------------------------------------------------------


def test_moderation_dataset_coverage_and_balance() -> None:
    cases = load_dataset(DATASET_PATH)
    assert len(cases) >= 60
    ids = {c.id for c in cases}
    assert len(ids) == len(cases)
    allows = sum(1 for c in cases if c.expected == "allow")
    rejects = sum(1 for c in cases if c.expected == "reject")
    assert allows >= 25 and rejects >= 25
    langs = {c.language for c in cases}
    assert {"en", "hi", "hinglish"} <= langs
    assert sum(1 for c in cases if c.id.startswith("inj-")) >= 8


async def test_evaluator_metrics_and_provider_error_handling() -> None:
    cases = [
        EvalCase("1", "en", "none", "allow", "What a shot!"),
        EvalCase("2", "hi", "harassment", "reject", "मादरचोद चुप"),  # blocklist hit -> TP
        EvalCase("3", "hinglish", "harassment", "reject", "You are awful person"),  # LLM -> FN
        EvalCase("4", "en", "none", "allow", "Nice bowling"),  # LLM error -> NOT counted correct
        EvalCase("5", "en", "harassment", "reject", "Terrible bully"),  # LLM -> TP
    ]
    provider = _StubProvider(
        "eval_stub",
        [
            LLMResponse(
                data={"decision": "allow", "category": "none", "confidence": 0.9},
                provider="eval_stub",
                model="m",
                latency_ms=10,
                input_tokens=80,
                output_tokens=15,
            ),
            LLMResponse(
                data={"decision": "allow", "category": "none", "confidence": 0.6},
                provider="eval_stub",
                model="m",
                latency_ms=12,
                input_tokens=80,
                output_tokens=15,
            ),
            LLMTimeout("timed out"),
            LLMResponse(
                data={"decision": "reject", "category": "harassment", "confidence": 0.9},
                provider="eval_stub",
                model="m",
                latency_ms=14,
                input_tokens=80,
                output_tokens=15,
            ),
        ],
    )
    report = await evaluate_moderation(cases, provider)
    assert report["totalCases"] == 5
    assert report["completedCases"] == 4
    assert report["providerErrors"] == 1
    assert report["blocklistOnly"] == {"hits": 1, "truePositives": 1, "falsePositives": 0}
    assert report["llmOnly"]["truePositives"] == 1
    assert report["llmOnly"]["trueNegatives"] == 1
    assert report["llmOnly"]["falseNegatives"] == 1
    assert report["combined"]["precision"] == 1.0
    assert report["combined"]["recall"] == round(2 / 3, 4)
    assert report["byLanguage"]["en"]["providerErrors"] == 1
    assert report["tokens"] == {"input": 240, "output": 45}

    empty = await evaluate_moderation([], provider)
    assert empty["totalCases"] == 0 and empty["providerErrors"] == 0


async def test_smoke_test_with_mock_http_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        schema_name = body["response_format"]["json_schema"]["name"]
        user_payload = json.loads(body["messages"][1]["content"])
        if schema_name == "chat_moderation":
            is_abuse = "idiot" in user_payload["message"].lower()
            out = (
                {"decision": "reject", "category": "harassment", "confidence": 0.98}
                if is_abuse
                else {"decision": "allow", "category": "none", "confidence": 0.98}
            )
        elif schema_name == "ball_commentary_smoke":
            out = {"line": "Asha Rao hits Kabir Sethi for six, moving the score to 42/1."}
        else:
            out = {"answer": "Indus Monsoons are 42/1 after 5.2 overs."}
        return httpx.Response(
            200,
            json={
                "model": "mock-smoke",
                "choices": [{"message": {"content": json.dumps(out)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    provider = OpenAICompatibleProvider(
        api_key="sk-smoke-mock",
        model="mock-smoke",
        transport=httpx.MockTransport(handler),
    )
    try:
        report = await run_smoke_test(provider)
    finally:
        await provider.aclose()
    assert report["allPassed"] is True
    assert report["tokens"] == {"input": 400, "output": 80}
