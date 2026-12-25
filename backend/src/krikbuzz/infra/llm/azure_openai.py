"""Azure OpenAI inference provider using the v1 Chat Completions endpoint.

Supports:
- API key authentication (`api-key` header)
- Optional Microsoft Entra ID / Managed Identity authentication (`Authorization: Bearer ...`)
  via lazy-loaded `azure.identity.aio.DefaultAzureCredential` (never triggers credential
  discovery unless `auth_mode="managed_identity"` is explicitly configured).
- Configurable model capability profiles (`max_tokens` vs `max_completion_tokens`, temperature
  omission for reasoning models, `json_schema` vs `json_object`, optional `reasoning_effort`).
- Shared long-lived `httpx.AsyncClient` with bounded pool limits and separate connect/read timeouts.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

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
    resolve_capabilities,
)

AzureAuthMode = Literal["api_key", "managed_identity"]
TokenGetter = Callable[[str], Awaitable[str]]
DEFAULT_AZURE_SCOPE = "https://ai.azure.com/.default"


class AzureOpenAIProvider:
    name = "azure_openai"

    def __init__(
        self,
        *,
        endpoint: str,
        deployment: str,
        auth_mode: AzureAuthMode = "api_key",
        api_key: str = "",
        api_version: str = "",
        token_scope: str = DEFAULT_AZURE_SCOPE,
        managed_identity_client_id: str = "",
        capabilities: ModelCapabilities | None = None,
        max_concurrency: int = 8,
        acquire_timeout_s: float = 0.5,
        connect_timeout_s: float = 2.0,
        token_getter: TokenGetter | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        clean_ep = endpoint.strip().rstrip("/")
        if not clean_ep or not clean_ep.startswith(("https://", "http://")):
            raise LLMConfigError("AZURE_OPENAI_ENDPOINT must be a valid https:// URL")
        clean_dep = deployment.strip()
        if not clean_dep:
            raise LLMConfigError("AZURE_OPENAI_DEPLOYMENT is required for azure_openai provider")
        if auth_mode == "api_key" and not api_key.strip():
            raise LLMConfigError("AZURE_OPENAI_API_KEY is required when auth_mode='api_key'")

        self.endpoint = clean_ep
        self.model = clean_dep
        self.auth_mode = auth_mode
        self._api_key = api_key.strip()
        self._api_version = api_version.strip()
        self._token_scope = token_scope.strip() or DEFAULT_AZURE_SCOPE
        self._mi_client_id = managed_identity_client_id.strip()
        self._capabilities = capabilities or resolve_capabilities(clean_dep)
        self._token_getter = token_getter
        self._credential: Any = None
        self._cred_lock = asyncio.Lock()

        # Use the Microsoft-recommended Azure OpenAI v1 API path by default; append legacy
        # api-version only when explicitly configured for older deployments.
        if self._api_version:
            self._chat_url = (
                f"{self.endpoint}/openai/deployments/{clean_dep}/chat/completions"
                f"?api-version={self._api_version}"
            )
        elif self.endpoint.endswith("/openai/v1"):
            self._chat_url = f"{self.endpoint}/chat/completions"
        else:
            self._chat_url = f"{self.endpoint}/openai/v1/chat/completions"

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

    async def _auth_headers(self) -> dict[str, str]:
        if self.auth_mode == "api_key":
            return {"api-key": self._api_key, "Content-Type": "application/json"}
        token = await self._get_bearer_token()
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    async def _get_bearer_token(self) -> str:
        if self._token_getter is not None:
            try:
                return await self._token_getter(self._token_scope)
            except Exception as exc:
                raise LLMConfigError("Azure managed identity token acquisition failed") from exc

        async with self._cred_lock:
            if self._credential is None:
                try:
                    from azure.identity.aio import (  # type: ignore[import-not-found]
                        DefaultAzureCredential,
                    )
                except ImportError as exc:
                    raise LLMConfigError(
                        "Managed identity requires optional package 'azure-identity'"
                    ) from exc
                kwargs: dict[str, Any] = {}
                if self._mi_client_id:
                    kwargs["managed_identity_client_id"] = self._mi_client_id
                self._credential = DefaultAzureCredential(**kwargs)
        try:
            tok = await self._credential.get_token(self._token_scope)
            return str(tok.token)
        except Exception as exc:
            raise LLMConfigError("Azure managed identity token acquisition failed") from exc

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
            raise LLMSaturated("Azure OpenAI concurrency limit reached") from exc

        started = time.perf_counter()
        try:
            headers = await self._auth_headers()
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
            per_timeout = max(0.1, timeout_s)
            timeout = httpx.Timeout(per_timeout, connect=min(self._connect_timeout_s, per_timeout))
            try:
                response = await asyncio.wait_for(
                    self._client.post(
                        self._chat_url,
                        json=body,
                        headers=headers,
                        timeout=timeout,
                    ),
                    timeout=per_timeout,
                )
            except (httpx.TimeoutException, TimeoutError) as exc:
                raise LLMTimeout("Azure OpenAI request timed out") from exc
            except httpx.RequestError as exc:
                raise LLMUnavailable("Azure OpenAI network error") from exc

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
        if self._credential is not None:
            close = getattr(self._credential, "close", None)
            if close is not None:
                await close()
            self._credential = None
