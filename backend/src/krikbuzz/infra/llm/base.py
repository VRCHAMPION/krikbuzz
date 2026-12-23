"""Provider-independent LLM interface and error hierarchy."""

from dataclasses import dataclass
from typing import Any, Protocol


class LLMError(Exception):
    """Base error for all LLM provider failures."""


class LLMConfigError(LLMError):
    """Missing or rejected API configuration/credentials (non-retryable)."""


class LLMTimeout(LLMError):
    """Provider request exceeded its allotted deadline."""


class LLMRateLimited(LLMError):
    """Provider responded with HTTP 429 or quota exhaustion."""


class LLMUnavailable(LLMError):
    """Provider outage, network failure, or HTTP 5xx."""


class LLMMalformedResponse(LLMError):
    """Provider returned unexpected payload, refusal, or invalid JSON."""


class LLMSaturated(LLMError):
    """Local bounded concurrency semaphore is full."""


@dataclass(frozen=True, slots=True)
class LLMResponse:
    data: dict[str, Any]
    provider: str
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None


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
