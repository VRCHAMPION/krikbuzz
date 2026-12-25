"""OpenAI-compatible Chat Completions adapter using strict JSON Schema structured outputs.

Works with OpenAI, Groq, Gemini OpenAI-compatible endpoints, OpenRouter, Cloudflare Workers AI,
or self-hosted vLLM/LiteLLM servers without vendor SDK lock-in. Uses bounded concurrency and
strict deadlines, parses `Retry-After`, and never logs API keys, headers, or user text.
"""

import asyncio
import time
from typing import Any

import httpx

from krikbuzz.infra.llm.base import (
    LLMConfigError,
    LLMResponse,
    LLMSaturated,
    LLMTimeout,
    LLMUnavailable,
)
from krikbuzz.infra.llm.capabilities import (
    ModelCapabilities,
    build_chat_body,
    parse_chat_response,
    parse_retry_after,
    resolve_capabilities,
)

# Backwards-compatible alias for any callers importing _parse_retry_after directly.
_parse_retry_after = parse_retry_after


class OpenAICompatibleProvider:
    name = "openai_compatible"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        capabilities: ModelCapabilities | None = None,
        max_concurrency: int = 8,
        acquire_timeout_s: float = 0.5,
        connect_timeout_s: float = 2.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMConfigError("AI_API_KEY is required for openai_compatible provider")
        if not model or not model.strip():
            raise LLMConfigError("AI_MODEL is required for openai_compatible provider")
        self._api_key = api_key
        self.model = model.strip()
        self.base_url = base_url.rstrip("/")
        self._endpoint = f"{self.base_url}/chat/completions"
        self._capabilities = capabilities or resolve_capabilities(self.model)
        limit = max(1, max_concurrency)
        self._semaphore = asyncio.Semaphore(limit)
        self._acquire_timeout_s = max(0.05, acquire_timeout_s)
        self._connect_timeout_s = max(0.2, connect_timeout_s)
        self._client = httpx.AsyncClient(
            transport=transport,
            follow_redirects=False,
            limits=httpx.Limits(
                max_connections=limit * 2,
                max_keepalive_connections=limit,
            ),
        )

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
    ) -> LLMResponse:
        acquire_wait = min(self._acquire_timeout_s, max(0.05, timeout_s))
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=acquire_wait)
        except TimeoutError as exc:
            raise LLMSaturated("LLM concurrency limit reached") from exc

        started = time.perf_counter()
        try:
            body = build_chat_body(
                model=self.model,
                system_prompt=system_prompt,
                user_payload=user_payload,
                schema=schema,
                schema_name=schema_name,
                max_tokens=max_tokens,
                temperature=temperature,
                capabilities=self._capabilities,
            )
            headers = {
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            }
            per_timeout = max(0.1, timeout_s)
            timeout = httpx.Timeout(per_timeout, connect=min(self._connect_timeout_s, per_timeout))
            try:
                response = await asyncio.wait_for(
                    self._client.post(
                        self._endpoint,
                        json=body,
                        headers=headers,
                        timeout=timeout,
                    ),
                    timeout=per_timeout,
                )
            except (httpx.TimeoutException, TimeoutError) as exc:
                raise LLMTimeout("LLM request timed out") from exc
            except httpx.RequestError as exc:
                raise LLMUnavailable("LLM network error") from exc

            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return parse_chat_response(
                response,
                provider_name=self.name,
                fallback_model=self.model,
                elapsed_ms=elapsed_ms,
            )
        finally:
            self._semaphore.release()

    async def aclose(self) -> None:
        await self._client.aclose()
