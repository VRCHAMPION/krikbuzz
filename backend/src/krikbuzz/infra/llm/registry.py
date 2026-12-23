"""Feature-isolated LLM router with bounded retries, backoff, and in-memory usage accounting.

Each feature (`moderation`, `commentary`, `ask`, `summary`) gets:
- Its own independent provider selection (shared base settings with per-feature overrides).
- Its own bounded concurrency semaphore so background commentary cannot starve interactive
  chat moderation or Ask the Match.
- Lightweight in-memory process counters (explicitly NOT durable billing records).
"""

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from krikbuzz.config import Settings
from krikbuzz.infra.llm.base import (
    ALL_AI_FEATURES,
    AIFeature,
    LLMConfigError,
    LLMProvider,
    LLMRateLimited,
    LLMResponse,
    LLMSaturated,
    LLMTimeout,
    is_retryable_error,
)
from krikbuzz.infra.llm.openai_compat import OpenAICompatibleProvider

log = logging.getLogger(__name__)


@dataclass
class FeatureUsage:
    """In-memory per-process operational counters (never contains prompts or secrets)."""

    requests: int = 0
    successes: int = 0
    failures: int = 0
    timeouts: int = 0
    rate_limits: int = 0
    retries: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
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
            "inputTokens": self.input_tokens,
            "outputTokens": self.output_tokens,
            "avgLatencyMs": avg_ms,
        }


@dataclass(slots=True)
class FeatureSlot:
    provider: LLMProvider | None
    semaphore: asyncio.Semaphore
    acquire_timeout_s: float = 0.5
    usage: FeatureUsage = field(default_factory=FeatureUsage)


class LLMRouter:
    """Routes structured JSON requests to per-feature providers with isolated capacity."""

    def __init__(self, slots: dict[AIFeature, FeatureSlot]) -> None:
        self._slots = slots

    def provider_for(self, feature: AIFeature) -> LLMProvider | None:
        slot = self._slots.get(feature)
        return slot.provider if slot is not None else None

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
        if slot is None or slot.provider is None:
            if slot is not None:
                slot.usage.requests += 1
                slot.usage.failures += 1
            raise LLMConfigError(f"AI provider is not configured for feature '{feature}'")

        provider = slot.provider
        try:
            await asyncio.wait_for(
                slot.semaphore.acquire(), timeout=min(slot.acquire_timeout_s, max(0.05, timeout_s))
            )
        except TimeoutError as exc:
            slot.usage.requests += 1
            slot.usage.failures += 1
            raise LLMSaturated(f"Feature '{feature}' concurrency limit reached") from exc

        deadline = time.monotonic() + max(0.15, timeout_s)
        allowed_retries = max(0, min(max_retries, 2))
        slot.usage.requests += 1
        last_exc: Exception | None = None

        try:
            for attempt in range(allowed_retries + 1):
                remaining = deadline - time.monotonic()
                if remaining < 0.1:
                    slot.usage.timeouts += 1
                    slot.usage.failures += 1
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
                    slot.usage.successes += 1
                    slot.usage.total_latency_ms += resp.latency_ms
                    if resp.input_tokens is not None:
                        slot.usage.input_tokens += resp.input_tokens
                    if resp.output_tokens is not None:
                        slot.usage.output_tokens += resp.output_tokens
                    return LLMResponse(
                        data=resp.data,
                        provider=resp.provider,
                        model=resp.model,
                        latency_ms=resp.latency_ms,
                        input_tokens=resp.input_tokens,
                        output_tokens=resp.output_tokens,
                        attempts=attempt + 1,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    last_exc = exc
                    if isinstance(exc, LLMTimeout):
                        slot.usage.timeouts += 1
                    elif isinstance(exc, LLMRateLimited):
                        slot.usage.rate_limits += 1
                    if not is_retryable_error(exc) or attempt >= allowed_retries:
                        slot.usage.failures += 1
                        raise
                    slot.usage.retries += 1
                    delay = self._backoff_delay(attempt, exc, deadline - time.monotonic())
                    if delay is None:
                        slot.usage.failures += 1
                        raise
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
            features[feat] = {
                "configured": slot.provider is not None,
                "provider": slot.provider.name if slot.provider else "disabled",
                "model": slot.provider.model if slot.provider else None,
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
    provider_name: str,
    api_key: str,
    model: str,
    base_url: str,
    max_concurrency: int,
    cache: dict[tuple[str, str, str, str], LLMProvider],
) -> LLMProvider | None:
    if provider_name != "openai_compatible":
        return None
    if not api_key.strip() or not model.strip():
        return None
    key = (provider_name, base_url.rstrip("/"), model.strip(), api_key)
    existing = cache.get(key)
    if existing is not None:
        return existing
    created = OpenAICompatibleProvider(
        api_key=api_key,
        model=model.strip(),
        base_url=base_url,
        max_concurrency=max_concurrency,
    )
    cache[key] = created
    return created


def build_llm_router(settings: Settings) -> LLMRouter:
    """Build per-feature isolated providers from environment settings (reusing HTTP clients)."""
    shared_key = settings.ai_api_key.get_secret_value() if settings.ai_api_key else ""
    shared_base = settings.ai_base_url
    shared_provider = settings.ai_provider
    cache: dict[tuple[str, str, str, str], LLMProvider] = {}

    def slot_for(
        *,
        provider_override: str = "",
        api_key_override: str = "",
        base_url_override: str = "",
        model_override: str = "",
        max_concurrency: int,
    ) -> FeatureSlot:
        eff_provider = provider_override or shared_provider
        eff_key = api_key_override or shared_key
        eff_base = base_url_override or shared_base
        eff_model = model_override or settings.ai_model
        provider = _create_provider(
            provider_name=eff_provider,
            api_key=eff_key,
            model=eff_model,
            base_url=eff_base,
            max_concurrency=settings.ai_max_concurrency,
            cache=cache,
        )
        return FeatureSlot(provider=provider, semaphore=asyncio.Semaphore(max(1, max_concurrency)))

    mod_key = (
        settings.ai_moderation_api_key.get_secret_value() if settings.ai_moderation_api_key else ""
    )
    slots: dict[AIFeature, FeatureSlot] = {
        "moderation": slot_for(
            provider_override=settings.ai_moderation_provider,
            api_key_override=mod_key,
            base_url_override=settings.ai_moderation_base_url,
            model_override=settings.ai_moderation_model,
            max_concurrency=settings.ai_moderation_max_concurrency,
        ),
        "commentary": slot_for(
            model_override=settings.ai_commentary_model,
            max_concurrency=settings.ai_commentary_max_concurrency,
        ),
        "ask": slot_for(
            model_override=settings.ai_ask_model,
            max_concurrency=settings.ai_ask_max_concurrency,
        ),
        "summary": slot_for(
            model_override=settings.ai_summary_model,
            max_concurrency=settings.ai_summary_max_concurrency,
        ),
    }
    return LLMRouter(slots)
