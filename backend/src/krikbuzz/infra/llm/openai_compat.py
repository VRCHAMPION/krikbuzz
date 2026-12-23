"""OpenAI-compatible Chat Completions adapter using strict JSON Schema structured outputs.

Works with OpenAI, Groq, Gemini OpenAI-compatible endpoints, OpenRouter, or self-hosted
vLLM/LiteLLM servers without vendor SDK lock-in. Uses bounded concurrency and timeouts, and
never logs API keys, headers, or submitted user text.
"""

import asyncio
import json
import time
from typing import Any

import httpx

from krikbuzz.infra.llm.base import (
    LLMConfigError,
    LLMMalformedResponse,
    LLMRateLimited,
    LLMResponse,
    LLMSaturated,
    LLMTimeout,
    LLMUnavailable,
)


class OpenAICompatibleProvider:
    name = "openai_compatible"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        max_concurrency: int = 8,
        acquire_timeout_s: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMConfigError("AI_API_KEY is required for openai_compatible provider")
        if not model or not model.strip():
            raise LLMConfigError("AI_MODEL is required for openai_compatible provider")
        self._api_key = api_key
        self.model = model.strip()
        self._endpoint = f"{base_url.rstrip('/')}/chat/completions"
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._acquire_timeout_s = max(0.05, acquire_timeout_s)
        self._client = httpx.AsyncClient(
            transport=transport,
            follow_redirects=False,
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
            body: dict[str, Any] = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_payload},
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema_name,
                        "strict": True,
                        "schema": schema,
                    },
                },
            }
            headers = {
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            }
            try:
                per_timeout = max(0.1, timeout_s)
                response = await asyncio.wait_for(
                    self._client.post(
                        self._endpoint,
                        json=body,
                        headers=headers,
                        timeout=per_timeout,
                    ),
                    timeout=per_timeout,
                )
            except (httpx.TimeoutException, TimeoutError) as exc:
                raise LLMTimeout("LLM request timed out") from exc
            except httpx.RequestError as exc:
                raise LLMUnavailable("LLM network error") from exc

            elapsed_ms = int((time.perf_counter() - started) * 1000)
            if response.status_code == 429:
                raise LLMRateLimited("LLM rate limited")
            if response.status_code in (401, 403):
                raise LLMConfigError("LLM credentials rejected")
            if response.status_code >= 500:
                raise LLMUnavailable(f"LLM upstream error ({response.status_code})")
            if response.status_code >= 400:
                raise LLMMalformedResponse(f"LLM rejected request ({response.status_code})")

            try:
                envelope = response.json()
            except ValueError as exc:
                raise LLMMalformedResponse("LLM returned non-JSON HTTP body") from exc
            if not isinstance(envelope, dict):
                raise LLMMalformedResponse("LLM response envelope must be an object")

            choices = envelope.get("choices")
            if not isinstance(choices, list) or not choices:
                raise LLMMalformedResponse("LLM response missing choices")
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            if not isinstance(message, dict):
                raise LLMMalformedResponse("LLM choice missing message object")
            if message.get("refusal"):
                raise LLMMalformedResponse("LLM refused structured output")
            content = message.get("content")
            if not isinstance(content, str) or not content.strip():
                raise LLMMalformedResponse("LLM response missing text content")
            try:
                parsed = json.loads(content)
            except ValueError as exc:
                raise LLMMalformedResponse("LLM content is not valid JSON") from exc
            if not isinstance(parsed, dict):
                raise LLMMalformedResponse("LLM structured output must be a JSON object")

            usage = envelope.get("usage")
            in_tok = usage.get("prompt_tokens") if isinstance(usage, dict) else None
            out_tok = usage.get("completion_tokens") if isinstance(usage, dict) else None
            return LLMResponse(
                data=parsed,
                provider=self.name,
                model=str(envelope.get("model") or self.model),
                latency_ms=elapsed_ms,
                input_tokens=in_tok if isinstance(in_tok, int) else None,
                output_tokens=out_tok if isinstance(out_tok, int) else None,
            )
        finally:
            self._semaphore.release()

    async def aclose(self) -> None:
        await self._client.aclose()
