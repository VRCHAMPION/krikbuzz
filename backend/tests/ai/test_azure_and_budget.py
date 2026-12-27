"""Phase 12 tests: Azure OpenAI v1 provider, capabilities, circuit breaker, durable budget, fallbacks, CLI."""

from __future__ import annotations

import asyncio
import email.utils
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.ai import AIBudgetGuard, BudgetPolicy
from krikbuzz.app.chat.moderation import ModerationService
from krikbuzz.app.commentary.worker import CommentaryWorker
from krikbuzz.app.live.service import LiveService
from krikbuzz.cli import ai_preflight, ai_smoke_test
from krikbuzz.config import Settings
from krikbuzz.domain.commentary import (
    build_commentary_input,
    build_deterministic_commentary,
    is_priority_delivery,
    validate_commentary,
)
from krikbuzz.infra.db import ai_usage
from krikbuzz.infra.llm import (
    AzureOpenAIProvider,
    CircuitBreaker,
    FeatureSlot,
    LLMBudgetExceeded,
    LLMCircuitOpen,
    LLMConfigError,
    LLMMalformedResponse,
    LLMResponse,
    LLMRouter,
    LLMUnavailable,
    build_llm_router,
    resolve_capabilities,
)
from krikbuzz.infra.llm.base import is_retryable_error
from krikbuzz.infra.llm.capabilities import parse_retry_after

DUMMY_DB = "postgresql+asyncpg://krikbuzz@127.0.0.1:5432/krikbuzz_test"
SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, database_url=DUMMY_DB, **overrides)  # type: ignore[arg-type]


def _ok_body(
    payload: dict[str, Any],
    *,
    model: str = "gpt-4.1-nano",
    in_tok: int = 120,
    cached_tok: int = 40,
    out_tok: int = 30,
    reason_tok: int = 10,
) -> dict[str, Any]:
    return {
        "model": model,
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": json.dumps(payload)},
            }
        ],
        "usage": {
            "prompt_tokens": in_tok,
            "completion_tokens": out_tok,
            "prompt_tokens_details": {"cached_tokens": cached_tok},
            "completion_tokens_details": {"reasoning_tokens": reason_tok},
        },
    }


def _ball(
    seq: int = 10,
    *,
    runs_bat: int = 0,
    extra_type: str = "none",
    extra_runs: int = 0,
    boundary: int | None = None,
    is_legal: bool = True,
    legal_in_over: int = 2,
    wicket: dict[str, Any] | None = None,
    score_runs: int = 42,
    score_wickets: int = 1,
    legal_balls: int = 32,
    overs: str = "5.2",
    target: int | None = None,
    innings_end: str | None = None,
    result: dict[str, Any] | None = None,
    batter: str = "Aarav Joshi",
    bowler: str = "Sam Wetherby",
) -> dict[str, Any]:
    return {
        "matchId": "demo",
        "seq": seq,
        "cycle": 1,
        "innings": 1 if target is None else 2,
        "over": 5,
        "ballInOver": legal_in_over,
        "legalBallsInOver": legal_in_over,
        "label": overs,
        "isLegal": is_legal,
        "battingTeam": {"id": "mon", "code": "MON", "name": "Indus Monsoons"},
        "batter": {"id": "mon-01", "name": batter},
        "nonStriker": {"id": "mon-02", "name": "Dev Iyer"},
        "bowler": {"id": "tha-01", "name": bowler},
        "runsOffBat": runs_bat,
        "extras": {"type": extra_type, "runs": extra_runs},
        "totalRuns": runs_bat + extra_runs,
        "boundary": boundary,
        "isFreeHit": False,
        "wicket": wicket,
        "scoreAfter": {
            "runs": score_runs,
            "wickets": score_wickets,
            "legalBalls": legal_balls,
            "overs": overs,
        },
        "crease": {
            "striker": {"id": "mon-01", "name": batter, "runs": runs_bat + 10, "balls": 8},
            "nonStriker": {"id": "mon-02", "name": "Dev Iyer", "runs": 12, "balls": 9},
        },
        "target": target,
        "inningsEnd": innings_end,
        "result": result,
    }


# --- Azure OpenAI v1 provider & capabilities -------------------------------------------------


async def test_azure_v1_url_headers_usage_and_capabilities() -> None:
    seen: list[tuple[str, dict[str, str], dict[str, Any]]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((str(req.url), dict(req.headers), json.loads(req.content)))
        return httpx.Response(200, json=_ok_body({"ok": True}, model="gpt-5-nano"))

    # Bare endpoint + reasoning model auto-detection.
    p_bare = AzureOpenAIProvider(
        endpoint="https://example.openai.azure.com",
        deployment="gpt-5-nano",
        api_key="az-secret-1",
        capabilities=resolve_capabilities("gpt-5-nano", reasoning_effort="minimal"),
        transport=httpx.MockTransport(handler),
    )
    # Already-suffixed /openai/v1 endpoint + standard model.
    p_v1 = AzureOpenAIProvider(
        endpoint="https://example.openai.azure.com/openai/v1",
        deployment="gpt-4.1-nano",
        api_key="az-secret-2",
        capabilities=resolve_capabilities("gpt-4.1-nano", response_format_mode="json_object"),
        transport=httpx.MockTransport(handler),
    )
    # Optional legacy api-version path.
    p_legacy = AzureOpenAIProvider(
        endpoint="https://example.openai.azure.com",
        deployment="gpt-4.1-nano",
        api_key="az-secret-3",
        api_version="2024-10-21",
        transport=httpx.MockTransport(handler),
    )
    try:
        resp = await p_bare.generate_json(
            system_prompt="sys",
            user_payload="{}",
            schema=SCHEMA,
            schema_name="t",
            max_tokens=64,
            temperature=0.3,
            timeout_s=2.0,
        )
        assert resp.provider == "azure_openai"
        assert resp.input_tokens == 120
        assert resp.cached_tokens == 40
        assert resp.output_tokens == 30
        assert resp.reasoning_tokens == 10
        assert resp.finish_reason == "stop"

        await p_v1.generate_json(
            system_prompt="sys",
            user_payload="{}",
            schema=SCHEMA,
            schema_name="t",
            max_tokens=64,
            temperature=0.2,
            timeout_s=2.0,
        )
        await p_legacy.generate_json(
            system_prompt="sys",
            user_payload="{}",
            schema=SCHEMA,
            schema_name="t",
            max_tokens=64,
            temperature=0.2,
            timeout_s=2.0,
        )
    finally:
        await p_bare.aclose()
        await p_v1.aclose()
        await p_legacy.aclose()

    url0, h0, b0 = seen[0]
    assert url0 == "https://example.openai.azure.com/openai/v1/chat/completions"
    assert h0["api-key"] == "az-secret-1"
    assert "authorization" not in h0
    assert b0["max_completion_tokens"] == 64 and "max_tokens" not in b0
    assert "temperature" not in b0
    assert b0["reasoning_effort"] == "minimal"
    assert b0["response_format"]["type"] == "json_schema"

    url1, h1, b1 = seen[1]
    assert url1 == "https://example.openai.azure.com/openai/v1/chat/completions"
    assert h1["api-key"] == "az-secret-2"
    assert b1["max_tokens"] == 64 and "max_completion_tokens" not in b1
    assert b1["temperature"] == 0.2
    assert b1["response_format"] == {"type": "json_object"}

    url2, _, _ = seen[2]
    assert (
        url2 == "https://example.openai.azure.com/openai/deployments/gpt-4.1-nano/chat/completions"
        "?api-version=2024-10-21"
    )


async def test_azure_managed_identity_and_error_redaction() -> None:
    scopes_seen: list[str] = []
    headers_seen: list[dict[str, str]] = []

    async def get_tok(scope: str) -> str:
        scopes_seen.append(scope)
        return "entra-bearer-token-xyz"

    def handler(req: httpx.Request) -> httpx.Response:
        headers_seen.append(dict(req.headers))
        return httpx.Response(200, json=_ok_body({"ok": True}))

    p = AzureOpenAIProvider(
        endpoint="https://example.openai.azure.com/openai/v1",
        deployment="gpt-4.1-nano",
        auth_mode="managed_identity",
        token_getter=get_tok,
        transport=httpx.MockTransport(handler),
    )
    try:
        resp = await p.generate_json(
            system_prompt="s",
            user_payload="{}",
            schema=SCHEMA,
            schema_name="t",
            max_tokens=32,
            temperature=0.0,
            timeout_s=2.0,
        )
        assert resp.data == {"ok": True}
    finally:
        await p.aclose()

    assert scopes_seen == ["https://ai.azure.com/.default"]
    assert headers_seen[0]["authorization"] == "Bearer entra-bearer-token-xyz"
    assert "api-key" not in headers_seen[0]

    # Token failure becomes non-retryable LLMConfigError without leaking secret text.
    async def bad_tok(_scope: str) -> str:
        raise RuntimeError("secret-token-leak-value")

    p_bad = AzureOpenAIProvider(
        endpoint="https://example.openai.azure.com/openai/v1",
        deployment="gpt-4.1-nano",
        auth_mode="managed_identity",
        token_getter=bad_tok,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(LLMConfigError) as exc:
            await p_bad.generate_json(
                system_prompt="s",
                user_payload="{}",
                schema=SCHEMA,
                schema_name="t",
                max_tokens=32,
                temperature=0.0,
                timeout_s=2.0,
            )
        assert "secret-token-leak-value" not in str(exc.value)
        assert not is_retryable_error(exc.value)
    finally:
        await p_bad.aclose()

    # No silent fallback from Azure OpenAI to a third-party key.
    s_incomplete = _settings(
        ai_provider="azure_openai",
        ai_api_key="sk-should-not-be-used",
        ai_model="third-party-model",
    )
    r = build_llm_router(s_incomplete)
    assert not r.is_configured("moderation")
    assert not r.is_configured("commentary")
    await r.aclose()


@pytest.mark.parametrize(
    ("status", "body", "exc_cls", "retryable", "content_filtered"),
    [
        (
            400,
            {"error": {"code": "unsupported_parameter", "param": "temperature"}},
            LLMConfigError,
            False,
            False,
        ),
        (
            400,
            {"error": {"code": "content_filter", "message": "sensitive-user-input"}},
            LLMConfigError,
            False,
            False,
        ),
        (408, {"error": "timeout"}, LLMUnavailable, True, False),
        (502, {"error": "bad_gateway"}, LLMUnavailable, True, False),
        (504, {"error": "gateway_timeout"}, LLMUnavailable, True, False),
        (
            200,
            {"choices": [{"finish_reason": "content_filter", "message": {"content": None}}]},
            LLMMalformedResponse,
            False,
            True,
        ),
        (
            200,
            {"choices": [{"finish_reason": "stop", "message": {"refusal": "policy"}}]},
            LLMMalformedResponse,
            False,
            True,
        ),
    ],
)
async def test_azure_error_mapping_and_content_filter(
    status: int,
    body: dict[str, Any],
    exc_cls: type[Exception],
    retryable: bool,
    content_filtered: bool,
) -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body)

    p = AzureOpenAIProvider(
        endpoint="https://example.openai.azure.com/openai/v1",
        deployment="gpt-4.1-nano",
        api_key="az-secret-never-print",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(exc_cls) as exc_info:
            await p.generate_json(
                system_prompt="s",
                user_payload="{}",
                schema=SCHEMA,
                schema_name="t",
                max_tokens=32,
                temperature=0.0,
                timeout_s=1.0,
            )
        err = exc_info.value
        assert "az-secret-never-print" not in str(err)
        assert "sensitive-user-input" not in str(err)
        assert is_retryable_error(err) is retryable
        if isinstance(err, LLMMalformedResponse):
            assert err.content_filtered is content_filtered
    finally:
        await p.aclose()


def test_parse_retry_after_numeric_and_http_date() -> None:
    assert parse_retry_after("3.5") == 3.5
    assert parse_retry_after("0") is None
    assert parse_retry_after("garbage") is None
    future = datetime.now(UTC) + timedelta(seconds=10)
    parsed = parse_retry_after(email.utils.format_datetime(future, usegmt=True))
    assert parsed is not None and 5.0 <= parsed <= 12.0


def test_circuit_breaker_transitions_and_single_probe() -> None:
    cb = CircuitBreaker(failure_threshold=2, cooldown_s=1.0)
    assert cb.state == "closed"
    assert cb.allow_request() is True
    cb.record_failure("timeout")
    assert cb.state == "closed"
    cb.record_failure("unavailable")
    assert cb.state == "open"
    assert cb.allow_request() is False

    # Force cooldown elapsed -> exactly one half-open probe allowed.
    cb._open_until = 0.0
    assert cb.state == "half_open"
    assert cb.allow_request() is True
    assert cb.allow_request() is False

    # Failed probe re-opens circuit; successful probe closes it.
    cb.record_failure("rate_limited")
    assert cb.state == "open"
    cb._open_until = 0.0
    assert cb.allow_request() is True
    cb.record_success()
    assert cb.state == "closed"
    assert cb.snapshot()["consecutiveFailures"] == 0


# --- Exact Decimal pricing & durable budget guard ---------------------------------------------


def test_compute_cost_usd_exact_decimal() -> None:
    # Default (OpenAI/Azure v1 inclusive): prompt_tokens includes cached_tokens AND
    # completion_tokens includes reasoning_tokens — neither may be double-billed.
    cost_inclusive = ai_usage.compute_cost_usd(
        input_tokens=1_000_000,
        cached_tokens=400_000,
        output_tokens=500_000,
        reasoning_tokens=100_000,
        price_input_per_mtok=Decimal("0.10"),
        price_cached_per_mtok=Decimal("0.025"),
        price_output_per_mtok=Decimal("0.40"),
        price_reasoning_per_mtok=Decimal("0.40"),
    )
    # 0.6M*0.10 + 0.4M*0.025 + 0.4M*0.40 + 0.1M*0.40 = 0.06 + 0.01 + 0.16 + 0.04 = 0.270000
    assert cost_inclusive == Decimal("0.270000")

    # Separate reasoning rate (inclusive split): 0.4M*0.40 + 0.1M*0.80 = 0.24 (+0.07 input = 0.31)
    cost_split_rate = ai_usage.compute_cost_usd(
        input_tokens=1_000_000,
        cached_tokens=400_000,
        output_tokens=500_000,
        reasoning_tokens=100_000,
        price_input_per_mtok=Decimal("0.10"),
        price_cached_per_mtok=Decimal("0.025"),
        price_output_per_mtok=Decimal("0.40"),
        price_reasoning_per_mtok=Decimal("0.80"),
    )
    assert cost_split_rate == Decimal("0.310000")

    # Exclusive provider mode: reasoning_tokens reported separately from output_tokens.
    cost_exclusive = ai_usage.compute_cost_usd(
        input_tokens=1_000_000,
        cached_tokens=400_000,
        output_tokens=500_000,
        reasoning_tokens=100_000,
        price_input_per_mtok=Decimal("0.10"),
        price_cached_per_mtok=Decimal("0.025"),
        price_output_per_mtok=Decimal("0.40"),
        price_reasoning_per_mtok=Decimal("0.40"),
        reasoning_included_in_output=False,
    )
    assert cost_exclusive == Decimal("0.310000")

    # Zero reasoning, reasoning > output clamp, negative/cached-over-input clamps, gpt-oss-120b.
    assert ai_usage.compute_cost_usd(
        input_tokens=580,
        cached_tokens=0,
        output_tokens=200,
        reasoning_tokens=0,
        price_input_per_mtok=Decimal("0.15"),
        price_cached_per_mtok=Decimal("0"),
        price_output_per_mtok=Decimal("0.60"),
        price_reasoning_per_mtok=Decimal("0"),
    ) == Decimal("0.000207")
    assert ai_usage.compute_cost_usd(
        input_tokens=580,
        cached_tokens=0,
        output_tokens=200,
        reasoning_tokens=120,
        price_input_per_mtok=Decimal("0.15"),
        price_cached_per_mtok=Decimal("0"),
        price_output_per_mtok=Decimal("0.60"),
        price_reasoning_per_mtok=Decimal("0.60"),
    ) == Decimal("0.000207")
    assert ai_usage.compute_cost_usd(
        input_tokens=100,
        cached_tokens=250,
        output_tokens=50,
        reasoning_tokens=120,
        price_input_per_mtok=Decimal("1.00"),
        price_cached_per_mtok=Decimal("0.50"),
        price_output_per_mtok=Decimal("2.00"),
        price_reasoning_per_mtok=Decimal("2.00"),
    ) == Decimal("0.000150")
    assert ai_usage.compute_cost_usd(
        input_tokens=-10,
        cached_tokens=-5,
        output_tokens=-2,
        reasoning_tokens=-1,
        price_input_per_mtok=Decimal("1.00"),
        price_cached_per_mtok=Decimal("0.50"),
        price_output_per_mtok=Decimal("2.00"),
        price_reasoning_per_mtok=Decimal("2.00"),
    ) == Decimal("0.000000")


async def test_parse_chat_response_rejects_bool_and_malformed_usage() -> None:
    from krikbuzz.infra.llm.capabilities import parse_chat_response

    resp = httpx.Response(
        200,
        json={
            "model": "gpt-oss-120b",
            "choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true}'}}],
            "usage": {
                "prompt_tokens": True,
                "completion_tokens": -5,
                "prompt_tokens_details": {"cached_tokens": "40"},
                "completion_tokens_details": {"reasoning_tokens": False},
            },
        },
    )
    parsed = parse_chat_response(
        resp, provider_name="azure_openai", fallback_model="gpt-oss-120b", elapsed_ms=12
    )
    assert parsed.input_tokens is None
    assert parsed.output_tokens is None
    assert parsed.cached_tokens is None
    assert parsed.reasoning_tokens is None


async def _reset_ai_budget(session_factory: async_sessionmaker[Any]) -> None:
    async with session_factory() as s, s.begin():
        await s.execute(text("DELETE FROM ai_usage_daily"))
        await s.execute(
            text(
                "UPDATE ai_budget_state SET total_spent_usd = 0, total_reserved_usd = 0 "
                "WHERE id = 1"
            )
        )


@pytest.mark.db
async def test_budget_guard_concurrency_reserve_rollover_restart_and_idempotency(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _reset_ai_budget(sessions)
    current_day = [date(2026, 12, 25)]
    policy = BudgetPolicy(
        enabled=True,
        total_budget_usd=Decimal("0.005000"),
        daily_budget_usd=Decimal("0.004000"),
        emergency_reserve_usd=Decimal("0.002000"),
        price_input_per_mtok=Decimal("1.00"),
        price_output_per_mtok=Decimal("1.00"),
    )
    guard = AIBudgetGuard(sessions, policy, today_fn=lambda: current_day[0])

    # Each call reserves (1000 + 1000) / 1M * $1 = $0.002000.
    # Daily cap $0.004000 allows EXACTLY 2 out of 6 concurrent requests!
    async def try_reserve() -> Any:
        try:
            return await guard.reserve(
                feature="ask",
                provider="azure_openai",
                deployment="gpt-4.1-nano",
                est_input_tokens=1000,
                max_output_tokens=1000,
            )
        except LLMBudgetExceeded:
            return None

    results = await asyncio.gather(*(try_reserve() for _ in range(6)))
    granted = [r for r in results if r is not None]
    assert len(granted) == 2

    # Settle first with uncertain billing (retains full estimate); duplicate settle is idempotent.
    await guard.settle(granted[0], succeeded=False, uncertain_billing=True)
    await guard.settle(granted[0], succeeded=False, uncertain_billing=True)
    # Settle second with actual smaller usage ($0.000500).
    await guard.settle(granted[1], succeeded=True, input_tokens=300, output_tokens=200)

    # Fresh instance (simulating restart) sees persisted spend: $0.002500.
    restarted = AIBudgetGuard(sessions, policy, today_fn=lambda: current_day[0])
    # Next UTC day resets daily cap, leaving total cap ($0.005000) minus emergency reserve ($0.002000)
    # = $0.003000 available to background `commentary`. $0.002500 spent -> $0.000500 left -> DENIED!
    current_day[0] = date(2026, 12, 26)
    with pytest.raises(LLMBudgetExceeded):
        await restarted.reserve(
            feature="commentary",
            provider="azure_openai",
            deployment="gpt-4.1-nano",
            est_input_tokens=1000,
            max_output_tokens=1000,
        )
    # Interactive `moderation` CAN still use the emergency reserve ($0.0025 + $0.002 <= $0.005)!
    mod_res = await restarted.reserve(
        feature="moderation",
        provider="azure_openai",
        deployment="gpt-4.1-nano",
        est_input_tokens=1000,
        max_output_tokens=1000,
    )
    await restarted.settle(mod_res, succeeded=True, input_tokens=100, output_tokens=50)

    # Multi-row summary for same feature (azure_openai + deterministic) sums without overwriting!
    await restarted.record_fallback(
        feature="commentary", provider="deterministic", deployment="priority_template"
    )
    await restarted.record_fallback(
        feature="commentary", provider="azure_openai", deployment="gpt-4.1-nano"
    )
    snap = await restarted.status_snapshot()
    assert snap["byFeature"]["commentary"]["fallbacks"] == 2
    assert len(snap["byFeature"]["commentary"]["providers"]) == 2
    assert len(snap["rows"]) >= 3
    await _reset_ai_budget(sessions)


# --- Commentary priority mode & deterministic fallbacks ---------------------------------------


def test_priority_delivery_and_deterministic_grounding() -> None:
    assert is_priority_delivery(_ball(runs_bat=0, legal_in_over=2)) is False
    assert is_priority_delivery(_ball(runs_bat=1, legal_in_over=3)) is False
    assert is_priority_delivery(_ball(runs_bat=4, boundary=4)) is True
    assert is_priority_delivery(_ball(runs_bat=6, boundary=6)) is True
    assert (
        is_priority_delivery(_ball(wicket={"kind": "bowled", "playerOut": "Aarav Joshi"})) is True
    )
    assert is_priority_delivery(_ball(runs_bat=0, legal_in_over=6, is_legal=True)) is True
    assert is_priority_delivery(_ball(runs_bat=0, legal_in_over=6, is_legal=False)) is False
    assert is_priority_delivery(_ball(target=100, score_runs=85, legal_balls=90)) is True
    assert is_priority_delivery(_ball(innings_end="overs")) is True

    samples = [_ball(seq=i, runs_bat=0) for i in range(3)] + [
        _ball(seq=10, runs_bat=1, score_runs=43),
        _ball(seq=11, runs_bat=2, score_runs=44),
        _ball(seq=12, runs_bat=4, boundary=4, score_runs=46),
        _ball(seq=13, runs_bat=6, boundary=6, score_runs=48),
        _ball(seq=14, runs_bat=0, extra_type="wide", extra_runs=1, is_legal=False, score_runs=43),
        _ball(
            seq=15, runs_bat=0, extra_type="no_ball", extra_runs=1, is_legal=False, score_runs=43
        ),
        _ball(seq=16, runs_bat=0, extra_type="leg_bye", extra_runs=1, score_runs=43),
        _ball(seq=17, runs_bat=0, extra_type="bye", extra_runs=2, score_runs=44),
        _ball(
            seq=18,
            wicket={"kind": "run_out", "playerOut": {"id": "mon-01", "name": "Aarav Joshi"}},
        ),
        _ball(
            seq=19,
            wicket={
                "kind": "bowled",
                "playerOut": {"id": "mon-01", "name": "Aarav Joshi"},
                "bowler": {"id": "tha-01", "name": "Sam Wetherby"},
            },
        ),
    ]
    for sample in samples:
        facts = build_commentary_input(sample)
        line = build_deterministic_commentary(facts)
        ok, reason = validate_commentary(line, facts)
        assert ok, f"Rejected deterministic line {line!r} ({reason}) for seq={sample['seq']}"
        if sample.get("wicket", {}) and sample["wicket"]["kind"] == "run_out":
            assert "Wetherby" not in line
        if sample["extras"]["type"] == "wide":
            assert "Joshi" not in line


class _FailProvider:
    name = "azure_openai"
    model = "gpt-4.1-nano"

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def generate_json(self, **_: Any) -> LLMResponse:
        raise self._exc

    async def aclose(self) -> None:
        return None


@pytest.mark.db
async def test_commentary_worker_priority_and_budget_fallback(
    sessions: async_sessionmaker[AsyncSession],
    service: LiveService,
) -> None:
    await _reset_ai_budget(sessions)
    # Create two real deliveries via LiveService, then set payloads explicitly so ball 1 is routine
    # and ball 2 is a boundary (priority), testing both deterministic paths end to end.
    t1 = await service.tick()
    t2 = await service.tick()
    assert t1 is not None and t2 is not None
    async with sessions() as s, s.begin():
        await s.execute(
            text("UPDATE balls SET payload = CAST(:p AS jsonb) WHERE seq = :seq"),
            {"seq": t1.seq, "p": json.dumps(_ball(seq=t1.seq, runs_bat=0))},
        )
        await s.execute(
            text("UPDATE balls SET payload = CAST(:p AS jsonb) WHERE seq = :seq"),
            {"seq": t2.seq, "p": json.dumps(_ball(seq=t2.seq, runs_bat=6, boundary=6))},
        )
        await s.execute(
            text("UPDATE ball_commentary SET next_attempt_at = now() - interval '1 second'")
        )

    router = LLMRouter(
        {
            "commentary": FeatureSlot(
                provider=_FailProvider(LLMBudgetExceeded("exhausted")),
                semaphore=asyncio.Semaphore(1),
            )
        }
    )
    worker = CommentaryWorker(
        sessions,
        router,
        batch_size=2,
        mode="priority",
    )
    processed = await worker.step_once(force_flush=True)
    assert processed == 2

    async with sessions() as s:
        rows = (
            await s.execute(
                text("SELECT seq, status, provider, model, text FROM ball_commentary ORDER BY seq")
            )
        ).all()
    assert len(rows) == 2
    assert (
        rows[0][1] == "ready"
        and rows[0][2] == "deterministic"
        and rows[0][3] == "priority_template"
    )
    assert (
        rows[1][1] == "ready" and rows[1][2] == "deterministic" and rows[1][3] == "budget_fallback"
    )
    assert worker.fallback_count == 2
    await _reset_ai_budget(sessions)
    # Leave live_database empty for downstream suites (e.g. tests/ask) that reuse it directly.
    async with sessions() as s, s.begin():
        await s.execute(
            text(
                "TRUNCATE TABLE predictions, leaderboard_totals, ops_events, outbox_events, "
                "ball_commentary, balls, simulator_leases, match_cycles, match_streams "
                "RESTART IDENTITY CASCADE"
            )
        )


# --- Moderation fail-closed & CLI -------------------------------------------------------------


async def test_moderation_fails_closed_on_circuit_budget_and_feature_flag() -> None:
    router = LLMRouter(
        {
            "moderation": FeatureSlot(
                provider=_FailProvider(LLMCircuitOpen("open")),
                semaphore=asyncio.Semaphore(1),
            )
        }
    )
    svc = ModerationService(None, router=router, timeout_s=1.0, max_retries=0)
    with pytest.raises(Exception, match="LLMCircuitOpen"):
        await svc.moderate("Hello everyone")

    router_b = LLMRouter(
        {
            "moderation": FeatureSlot(
                provider=_FailProvider(LLMBudgetExceeded("budget")),
                semaphore=asyncio.Semaphore(1),
            )
        }
    )
    svc_b = ModerationService(None, router=router_b, timeout_s=1.0, max_retries=0)
    with pytest.raises(Exception, match="LLMBudgetExceeded"):
        await svc_b.moderate("Hello everyone")

    r_disabled = build_llm_router(
        _settings(
            ai_provider="azure_openai",
            azure_openai_endpoint="https://example.openai.azure.com/openai/v1",
            azure_openai_deployment="gpt-4.1-nano",
            azure_openai_api_key="az-key",
            ai_moderation_enabled=False,
        )
    )
    assert not r_disabled.is_configured("moderation")
    assert r_disabled.is_configured("commentary")
    await r_disabled.aclose()


def test_cli_ai_preflight(capsys: pytest.CaptureFixture[str]) -> None:
    s_bad = _settings(ai_provider="azure_openai")
    assert ai_preflight(s_bad) == 1
    out_bad = json.loads(capsys.readouterr().out)
    assert out_bad["readyForLiveSmokeTest"] is False
    assert out_bad["issues"]

    s_good = _settings(
        ai_provider="azure_openai",
        azure_openai_endpoint="https://example.openai.azure.com/openai/v1",
        azure_openai_deployment="gpt-4.1-nano",
        azure_openai_auth_mode="managed_identity",
    )
    assert ai_preflight(s_good) == 0
    out_good = json.loads(capsys.readouterr().out)
    assert out_good["readyForLiveSmokeTest"] is True
    assert out_good["azureAuthMode"] == "managed_identity"


async def test_cli_ai_smoke_test_guards() -> None:
    s_good = _settings(
        ai_provider="azure_openai",
        azure_openai_endpoint="https://example.openai.azure.com/openai/v1",
        azure_openai_deployment="gpt-4.1-nano",
        azure_openai_auth_mode="managed_identity",
    )
    assert await ai_smoke_test(s_good, confirm_live=False) == 2
    assert await ai_smoke_test(_settings(ai_provider="disabled"), confirm_live=True) == 2


async def test_cli_ai_smoke_test_includes_over_and_passes_validation(
    live_database: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen_facts: list[dict[str, Any]] = []

    class _SmokeRouter:
        def set_budget_guard(self, _guard: Any) -> None:
            return

        def is_configured(self, _feature: str) -> bool:
            return True

        async def generate_json(self, feature: str, **kwargs: Any) -> LLMResponse:
            if feature == "moderation":
                return LLMResponse(
                    data={"decision": "allow", "category": "none", "confidence": 0.99},
                    provider="azure_openai",
                    model="mock-gpt-oss-120b",
                    latency_ms=10,
                    input_tokens=20,
                    output_tokens=10,
                )
            batch = json.loads(kwargs["user_payload"])
            seen_facts.extend(batch)
            return LLMResponse(
                data={
                    "items": [
                        {
                            "s": batch[0]["s"],
                            "c": "Four for Iyengar off Wetherby!",
                        }
                    ]
                },
                provider="azure_openai",
                model="mock-gpt-oss-120b",
                latency_ms=15,
                input_tokens=40,
                output_tokens=15,
            )

        async def aclose(self) -> None:
            return

    import krikbuzz.infra.llm as llm_mod

    monkeypatch.setattr(llm_mod, "build_llm_router", lambda _settings: _SmokeRouter())
    s_live = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=live_database,
        ai_provider="azure_openai",
        azure_openai_endpoint="https://example.openai.azure.com/openai/v1",
        azure_openai_deployment="gpt-oss-120b",
        azure_openai_auth_mode="managed_identity",
    )
    rc = await ai_smoke_test(s_live, confirm_live=True)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert seen_facts and seen_facts[0]["s"] == 1 and seen_facts[0]["ov"] == "0.1"
    assert seen_facts[0]["bd"] == 4
    assert out["results"]["moderation"]["ok"] is True
    assert out["results"]["commentary"]["ok"] is True
    assert out["results"]["commentary"]["invalidReason"] is None
