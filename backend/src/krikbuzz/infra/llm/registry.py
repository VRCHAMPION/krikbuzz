"""Feature-isolated LLM router with circuit breaker, durable budget hook, and bounded retries.

Each feature (`moderation`, `commentary`, `ask`, `summary`) gets:
- Its own independent provider selection and feature flag (explicit; never silently falls back
  from Azure OpenAI to a third-party provider).
- Its own bounded concurrency semaphore so background commentary cannot starve interactive
  chat moderation or Ask the Match.
- Circuit-breaker protection so a failing provider stops wasting slots/time immediately.
- Optional durable PostgreSQL `BudgetGuard` reservation & settlement hooks.
"""

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from krikbuzz.config import Settings
from krikbuzz.infra.llm.azure_openai import AzureOpenAIProvider
from krikbuzz.infra.llm.base import (
    ALL_AI_FEATURES,
    AIFeature,
    LLMBudgetExceeded,
    LLMCircuitOpen,
    LLMConfigError,
    LLMProvider,
    LLMRateLimited,
    LLMResponse,
    LLMSaturated,
    LLMTimeout,
    LLMUnavailable,
    is_retryable_error,
)
from krikbuzz.infra.llm.capabilities import resolve_capabilities
from krikbuzz.infra.llm.circuit_breaker import CircuitBreaker
from krikbuzz.infra.llm.openai_compat import OpenAICompatibleProvider

log = logging.getLogger(__name__)


class BudgetGuard(Protocol):
    """Durable atomic reservation/settlement contract implemented by `app.ai.budget`."""

    async def reserve(
        self,
        *,
        feature: str,
        provider: str,
        deployment: str,
        est_input_tokens: int,
        max_output_tokens: int,
    ) -> Any: ...

    async def settle(
        self,
        reservation: Any,
        *,
        succeeded: bool,
        input_tokens: int | None = None,
        cached_tokens: int | None = None,
        output_tokens: int | None = None,
        reasoning_tokens: int | None = None,
        retries: int = 0,
        uncertain_billing: bool = False,
    ) -> None: ...


@dataclass
class FeatureUsage:
    """In-memory per-process operational counters (never contains prompts or secrets)."""

    requests: int = 0
    successes: int = 0
    failures: int = 0
    timeouts: int = 0
    rate_limits: int = 0
    retries: int = 0
    circuit_rejects: int = 0
    budget_rejects: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_latency_ms: int = 0

    def snapshot(self) -> dict[str, Any]:
        avg_ms = round(self.total_latency_ms / self.successes, 1) if self.successes else None
        return {
            "requests": self.requests,
            "successes": self.successes,
            "failures": self.failures,
            "timeouts": self.timeouts,
            "rateLimits": self.rate_limits,
            "retries": self.retries,
            "circuitRejects": self.circuit_rejects,
            "budgetRejects": self.budget_rejects,
            "inputTokens": self.input_tokens,
            "cachedTokens": self.cached_tokens,
            "outputTokens": self.output_tokens,
            "reasoningTokens": self.reasoning_tokens,
            "avgLatencyMs": avg_ms,
        }


@dataclass(slots=True)
class FeatureSlot:
    provider: LLMProvider | None
    semaphore: asyncio.Semaphore
    acquire_timeout_s: float = 0.5
    enabled: bool = True
    breaker: CircuitBreaker = field(default_factory=CircuitBreaker)
    usage: FeatureUsage = field(default_factory=FeatureUsage)


class LLMRouter:
    """Routes structured JSON requests to per-feature providers with isolated capacity."""

    def __init__(
        self,
        slots: dict[AIFeature, FeatureSlot],
        *,
        budget_guard: BudgetGuard | None = None,
    ) -> None:
        self._slots = slots
        self._budget = budget_guard

    def set_budget_guard(self, guard: BudgetGuard | None) -> None:
        self._budget = guard

    def provider_for(self, feature: AIFeature) -> LLMProvider | None:
        slot = self._slots.get(feature)
        if slot is None or not slot.enabled:
            return None
        return slot.provider

    def is_configured(self, feature: AIFeature) -> bool:
        return self.provider_for(feature) is not None

    async def generate_json(
        self,
        feature: AIFeature,
        *,
        system_prompt: str,
        user_payload: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int,
        temperature: float = 0.0,
        timeout_s: float = 4.0,
        max_retries: int = 1,
    ) -> LLMResponse:
        slot = self._slots.get(feature)
        if slot is None or not slot.enabled or slot.provider is None:
            if slot is not None:
                slot.usage.requests += 1
                slot.usage.failures += 1
            raise LLMConfigError(f"AI provider is not configured for feature '{feature}'")

        provider = slot.provider
        if not slot.breaker.allow_request():
            slot.usage.requests += 1
            slot.usage.circuit_rejects += 1
            slot.usage.failures += 1
            raise LLMCircuitOpen(f"Circuit breaker open for feature '{feature}'")

        try:
            await asyncio.wait_for(
                slot.semaphore.acquire(), timeout=min(slot.acquire_timeout_s, max(0.05, timeout_s))
            )
        except TimeoutError as exc:
            slot.usage.requests += 1
            slot.usage.failures += 1
            raise LLMSaturated(f"Feature '{feature}' concurrency limit reached") from exc

        # Rough conservative input token estimate (~3.5 chars/token + overhead) for pre-reservation.
        est_input = max(32, (len(system_prompt) + len(user_payload)) // 3 + 32)
        reservation = None
        if self._budget is not None:
            try:
                reservation = await self._budget.reserve(
                    feature=feature,
                    provider=provider.name,
                    deployment=provider.model,
                    est_input_tokens=est_input,
                    max_output_tokens=max_tokens,
                )
            except LLMBudgetExceeded:
                slot.semaphore.release()
                slot.usage.requests += 1
                slot.usage.budget_rejects += 1
                slot.usage.failures += 1
                raise

        deadline = time.monotonic() + max(0.15, timeout_s)
        allowed_retries = max(0, min(max_retries, 2))
        slot.usage.requests += 1
        retries_used = 0
        settled = False
        cancelled = False
        last_exc: Exception | None = None

        try:
            for attempt in range(allowed_retries + 1):
                remaining = deadline - time.monotonic()
                if remaining < 0.1:
                    slot.usage.timeouts += 1
                    slot.usage.failures += 1
                    slot.breaker.record_failure("timeout")
                    raise LLMTimeout(f"Feature '{feature}' deadline exceeded")
                try:
                    per_attempt = (
                        min(2.5, remaining) if attempt == 0 and allowed_retries else remaining
                    )
                    resp = await provider.generate_json(
                        system_prompt=system_prompt,
                        user_payload=user_payload,
                        schema=schema,
                        schema_name=schema_name,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        timeout_s=per_attempt,
                    )
                    slot.breaker.record_success()
                    slot.usage.successes += 1
                    slot.usage.total_latency_ms += resp.latency_ms
                    if resp.input_tokens is not None:
                        slot.usage.input_tokens += resp.input_tokens
                    if resp.cached_tokens is not None:
                        slot.usage.cached_tokens += resp.cached_tokens
                    if resp.output_tokens is not None:
                        slot.usage.output_tokens += resp.output_tokens
                    if resp.reasoning_tokens is not None:
                        slot.usage.reasoning_tokens += resp.reasoning_tokens
                    if self._budget is not None and reservation is not None:
                        await self._budget.settle(
                            reservation,
                            succeeded=True,
                            input_tokens=resp.input_tokens,
                            cached_tokens=resp.cached_tokens,
                            output_tokens=resp.output_tokens,
                            reasoning_tokens=resp.reasoning_tokens,
                            retries=retries_used,
                        )
                        settled = True
                    return LLMResponse(
                        data=resp.data,
                        provider=resp.provider,
                        model=resp.model,
                        latency_ms=resp.latency_ms,
                        input_tokens=resp.input_tokens,
                        output_tokens=resp.output_tokens,
                        cached_tokens=resp.cached_tokens,
                        reasoning_tokens=resp.reasoning_tokens,
                        finish_reason=resp.finish_reason,
                        attempts=attempt + 1,
                    )
                except asyncio.CancelledError:
                    cancelled = True
                    raise
                except Exception as exc:
                    last_exc = exc
                    if isinstance(exc, LLMTimeout):
                        slot.usage.timeouts += 1
                        slot.breaker.record_failure("timeout")
                    elif isinstance(exc, LLMRateLimited):
                        slot.usage.rate_limits += 1
                        slot.breaker.record_failure("rate_limited")
                    elif isinstance(exc, LLMUnavailable):
                        slot.breaker.record_failure("unavailable")
                    if not is_retryable_error(exc) or attempt >= allowed_retries:
                        slot.usage.failures += 1
                        raise
                    delay = self._backoff_delay(attempt, exc, deadline - time.monotonic())
                    if delay is None:
                        slot.usage.failures += 1
                        raise
                    retries_used += 1
                    slot.usage.retries += 1
                    log.warning(
                        "llm_retry",
                        extra={
                            "feature": feature,
                            "provider": provider.name,
                            "error_type": type(exc).__name__,
                            "attempt": attempt + 1,
                            "delay_ms": int(delay * 1000),
                        },
                    )
                    await asyncio.sleep(delay)
            slot.usage.failures += 1
            assert last_exc is not None
            raise last_exc
        finally:
            if self._budget is not None and reservation is not None and not settled:
                uncertain = cancelled or isinstance(last_exc, LLMTimeout)
                try:
                    await self._budget.settle(
                        reservation,
                        succeeded=False,
                        retries=retries_used,
                        uncertain_billing=uncertain,
                    )
                except Exception as settle_exc:
                    log.warning(
                        "budget_settle_failed",
                        extra={"feature": feature, "error_type": type(settle_exc).__name__},
                    )
            slot.semaphore.release()

    def _backoff_delay(self, attempt: int, exc: Exception, remaining_s: float) -> float | None:
        if remaining_s < 0.25:
            return None
        if isinstance(exc, LLMRateLimited) and exc.retry_after_s is not None:
            return exc.retry_after_s if exc.retry_after_s <= remaining_s - 0.15 else None
        base = min(1.5, 0.15 * (2**attempt))
        jitter = 0.5 + (secrets.randbelow(1000) / 1000.0)
        return min(base * jitter, max(0.05, remaining_s - 0.15))

    def status_snapshot(self) -> dict[str, Any]:
        """Safe aggregate operational status (zero API keys, headers, prompts, or user data)."""
        features: dict[str, Any] = {}
        for feat in ALL_AI_FEATURES:
            slot = self._slots.get(feat)
            if slot is None:
                continue
            active = slot.enabled and slot.provider is not None
            features[feat] = {
                "enabled": slot.enabled,
                "configured": active,
                "provider": slot.provider.name if active and slot.provider else "disabled",
                "deployment": slot.provider.model if active and slot.provider else None,
                "circuitBreaker": slot.breaker.snapshot(),
                "usage": slot.usage.snapshot(),
            }
        return {
            "scope": "in_memory_process",
            "features": features,
        }

    async def aclose(self) -> None:
        closed: set[int] = set()
        for slot in self._slots.values():
            if slot.provider is not None and id(slot.provider) not in closed:
                closed.add(id(slot.provider))
                await slot.provider.aclose()


def _create_provider(
    *,
    settings: Settings,
    provider_name: str,
    api_key: str,
    model: str,
    base_url: str,
    max_concurrency: int,
    cache: dict[tuple[str, ...], LLMProvider],
) -> LLMProvider | None:
    if provider_name == "openai_compatible":
        if not api_key.strip() or not model.strip():
            return None
        key: tuple[str, ...] = (provider_name, base_url.rstrip("/"), model.strip(), api_key)
        existing = cache.get(key)
        if existing is not None:
            return existing
        caps = resolve_capabilities(
            model,
            max_tokens_param=settings.azure_openai_max_tokens_param,
            supports_temperature=settings.azure_openai_supports_temperature,
            response_format_mode=settings.azure_openai_response_format,
            reasoning_effort=settings.azure_openai_reasoning_effort,
        )
        created: LLMProvider = OpenAICompatibleProvider(
            api_key=api_key,
            model=model.strip(),
            base_url=base_url,
            capabilities=caps,
            max_concurrency=max_concurrency,
            connect_timeout_s=settings.ai_connect_timeout_s,
        )
        cache[key] = created
        return created

    if provider_name == "azure_openai":
        endpoint = settings.azure_openai_endpoint.strip()
        deployment = model.strip() or settings.azure_openai_deployment.strip()
        az_key = (
            settings.azure_openai_api_key.get_secret_value()
            if settings.azure_openai_api_key
            else ""
        )
        if not endpoint or not deployment:
            return None
        if settings.azure_openai_auth_mode == "api_key" and not az_key.strip():
            return None
        key = (
            provider_name,
            endpoint.rstrip("/"),
            deployment,
            settings.azure_openai_auth_mode,
            settings.azure_openai_api_version,
            settings.azure_managed_identity_client_id,
            az_key,
        )
        existing = cache.get(key)
        if existing is not None:
            return existing
        caps = resolve_capabilities(
            deployment,
            max_tokens_param=settings.azure_openai_max_tokens_param,
            supports_temperature=settings.azure_openai_supports_temperature,
            response_format_mode=settings.azure_openai_response_format,
            reasoning_effort=settings.azure_openai_reasoning_effort,
        )
        created = AzureOpenAIProvider(
            endpoint=endpoint,
            deployment=deployment,
            auth_mode=settings.azure_openai_auth_mode,
            api_key=az_key,
            api_version=settings.azure_openai_api_version,
            token_scope=settings.azure_openai_token_scope,
            managed_identity_client_id=settings.azure_managed_identity_client_id,
            capabilities=caps,
            max_concurrency=max_concurrency,
            connect_timeout_s=settings.ai_connect_timeout_s,
        )
        cache[key] = created
        return created

    return None


def build_llm_router(settings: Settings) -> LLMRouter:
    """Build per-feature isolated providers from environment settings (reusing HTTP clients)."""
    shared_key = settings.ai_api_key.get_secret_value() if settings.ai_api_key else ""
    shared_base = settings.ai_base_url
    shared_provider = settings.ai_provider
    cache: dict[tuple[str, ...], LLMProvider] = {}

    def make_breaker() -> CircuitBreaker:
        return CircuitBreaker(
            failure_threshold=settings.ai_circuit_failure_threshold,
            cooldown_s=settings.ai_circuit_cooldown_s,
        )

    def slot_for(
        *,
        enabled: bool = True,
        provider_override: str = "",
        api_key_override: str = "",
        base_url_override: str = "",
        model_override: str = "",
        deployment_override: str = "",
        max_concurrency: int,
    ) -> FeatureSlot:
        eff_provider = provider_override or shared_provider
        eff_key = api_key_override or shared_key
        eff_base = base_url_override or shared_base
        eff_model = (
            deployment_override or model_override or settings.ai_model
            if eff_provider != "azure_openai"
            else (deployment_override or settings.azure_openai_deployment or model_override)
        )
        provider = (
            _create_provider(
                settings=settings,
                provider_name=eff_provider,
                api_key=eff_key,
                model=eff_model,
                base_url=eff_base,
                max_concurrency=settings.ai_max_concurrency,
                cache=cache,
            )
            if enabled
            else None
        )
        return FeatureSlot(
            provider=provider,
            semaphore=asyncio.Semaphore(max(1, max_concurrency)),
            enabled=enabled,
            breaker=make_breaker(),
        )

    mod_key = (
        settings.ai_moderation_api_key.get_secret_value() if settings.ai_moderation_api_key else ""
    )
    slots: dict[AIFeature, FeatureSlot] = {
        "moderation": slot_for(
            enabled=settings.ai_moderation_enabled,
            provider_override=settings.ai_moderation_provider,
            api_key_override=mod_key,
            base_url_override=settings.ai_moderation_base_url,
            model_override=settings.ai_moderation_model,
            deployment_override=settings.ai_moderation_deployment,
            max_concurrency=settings.ai_moderation_max_concurrency,
        ),
        "commentary": slot_for(
            enabled=settings.ai_commentary_enabled,
            model_override=settings.ai_commentary_model,
            deployment_override=settings.ai_commentary_deployment,
            max_concurrency=settings.ai_commentary_max_concurrency,
        ),
        "ask": slot_for(
            enabled=settings.ai_ask_enabled,
            model_override=settings.ai_ask_model,
            deployment_override=settings.ai_ask_deployment,
            max_concurrency=settings.ai_ask_max_concurrency,
        ),
        "summary": slot_for(
            enabled=settings.ai_summary_enabled,
            model_override=settings.ai_summary_model,
            deployment_override=settings.ai_summary_deployment,
            max_concurrency=settings.ai_summary_max_concurrency,
        ),
    }
    return LLMRouter(slots)
