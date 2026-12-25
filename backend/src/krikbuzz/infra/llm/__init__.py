"""Provider-independent LLM infrastructure exports."""

from krikbuzz.infra.llm.azure_openai import AzureOpenAIProvider
from krikbuzz.infra.llm.base import (
    ALL_AI_FEATURES,
    AIFeature,
    LLMBudgetExceeded,
    LLMCircuitOpen,
    LLMConfigError,
    LLMError,
    LLMMalformedResponse,
    LLMProvider,
    LLMRateLimited,
    LLMResponse,
    LLMSaturated,
    LLMTimeout,
    LLMUnavailable,
    is_retryable_error,
)
from krikbuzz.infra.llm.capabilities import ModelCapabilities, resolve_capabilities
from krikbuzz.infra.llm.circuit_breaker import CircuitBreaker
from krikbuzz.infra.llm.openai_compat import OpenAICompatibleProvider
from krikbuzz.infra.llm.registry import FeatureSlot, FeatureUsage, LLMRouter, build_llm_router

__all__ = [
    "ALL_AI_FEATURES",
    "AIFeature",
    "AzureOpenAIProvider",
    "CircuitBreaker",
    "FeatureSlot",
    "FeatureUsage",
    "LLMBudgetExceeded",
    "LLMCircuitOpen",
    "LLMConfigError",
    "LLMError",
    "LLMMalformedResponse",
    "LLMProvider",
    "LLMRateLimited",
    "LLMResponse",
    "LLMRouter",
    "LLMSaturated",
    "LLMTimeout",
    "LLMUnavailable",
    "ModelCapabilities",
    "OpenAICompatibleProvider",
    "build_llm_router",
    "is_retryable_error",
    "resolve_capabilities",
]
