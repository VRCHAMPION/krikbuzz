"""Reusable LLM provider abstractions for moderation, commentary, summaries, and Ask."""

from krikbuzz.infra.llm.base import (
    ALL_AI_FEATURES,
    AIFeature,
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
from krikbuzz.infra.llm.openai_compat import OpenAICompatibleProvider
from krikbuzz.infra.llm.registry import FeatureSlot, FeatureUsage, LLMRouter, build_llm_router

__all__ = [
    "ALL_AI_FEATURES",
    "AIFeature",
    "FeatureSlot",
    "FeatureUsage",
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
    "OpenAICompatibleProvider",
    "build_llm_router",
    "is_retryable_error",
]
