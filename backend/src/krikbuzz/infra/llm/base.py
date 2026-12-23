"""Provider-independent LLM interface and error hierarchy."""

from dataclasses import dataclass
from typing import Any, Literal, Protocol

AIFeature = Literal["moderation", "commentary", "ask", "summary", "smoke_test"]
ALL_AI_FEATURES: tuple[AIFeature, ...] = ("moderation", "commentary", "ask", "summary")


class LLMError(Exception):
    """Base error for all LLM provider failures."""


class LLMConfigError(LLMError):
    """Missing or rejected API configuration/credentials/model (non-retryable)."""


class LLMTimeout(LLMError):
    """Provider request exceeded its allotted deadline."""


class LLMRateLimited(LLMError):
    """Provider responded with HTTP 429 or quota exhaustion."""

    def __init__(self, message: str = "LLM rate limited", *, retry_after_s: float | None = None):
        super().__init__(message)
        self.retry_after_s = retry_after_s


class LLMUnavailable(LLMError):
    """Provider outage, network failure, or HTTP 5xx."""


class LLMMalformedResponse(LLMError):
    """Provider returned unexpected payload, refusal, or invalid JSON."""


class LLMSaturated(LLMError):
    """Local bounded concurrency semaphore is full."""


def is_retryable_error(exc: BaseException) -> bool:
    """True only for temporary errors where a bounded retry may succeed."""
    return isinstance(exc, (LLMTimeout, LLMUnavailable, LLMRateLimited, LLMMalformedResponse))


@dataclass(frozen=True, slots=True)
class LLMResponse:
    data: dict[str, Any]
    provider: str
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    attempts: int = 1


class LLMProvider(Protocol):
    """Minimal structured-JSON generation contract shared across AI features."""

    name: str
    model: str

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int,
        temperature: float,
        timeout_s: float,
    ) -> LLMResponse: ...

    async def aclose(self) -> None: ...
