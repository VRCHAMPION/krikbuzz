"""Model capability resolution and shared Chat Completions response parsing."""

import email.utils
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from krikbuzz.infra.llm.base import (
    LLMConfigError,
    LLMMalformedResponse,
    LLMRateLimited,
    LLMResponse,
    LLMUnavailable,
)

MaxTokensParam = Literal["auto", "max_tokens", "max_completion_tokens"]
ResponseFormatMode = Literal["json_schema", "json_object"]


@dataclass(frozen=True, slots=True)
class ModelCapabilities:
    max_tokens_param: Literal["max_tokens", "max_completion_tokens"]
    supports_temperature: bool
    response_format_mode: ResponseFormatMode
    reasoning_effort: str | None = None


def _is_reasoning_family(model: str) -> bool:
    low = model.strip().lower()
    return low.startswith(("gpt-5", "o1", "o3", "o4")) or "-gpt-5" in low


def resolve_capabilities(
    model: str,
    *,
    max_tokens_param: MaxTokensParam = "auto",
    supports_temperature: bool | None = None,
    response_format_mode: ResponseFormatMode = "json_schema",
    reasoning_effort: str = "",
) -> ModelCapabilities:
    reasoning = _is_reasoning_family(model)
    eff_tokens: Literal["max_tokens", "max_completion_tokens"]
    if max_tokens_param == "auto":
        eff_tokens = "max_completion_tokens" if reasoning else "max_tokens"
    else:
        eff_tokens = max_tokens_param
    eff_temp = (not reasoning) if supports_temperature is None else supports_temperature
    eff_effort = reasoning_effort.strip().lower() or None
    return ModelCapabilities(
        max_tokens_param=eff_tokens,
        supports_temperature=eff_temp,
        response_format_mode=response_format_mode,
        reasoning_effort=eff_effort,
    )


def build_chat_body(
    *,
    model: str,
    system_prompt: str,
    user_payload: str,
    schema: dict[str, Any],
    schema_name: str,
    max_tokens: int,
    temperature: float,
    capabilities: ModelCapabilities,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_payload},
        ],
        capabilities.max_tokens_param: max_tokens,
    }
    if capabilities.supports_temperature:
        body["temperature"] = temperature
    if capabilities.reasoning_effort is not None:
        body["reasoning_effort"] = capabilities.reasoning_effort
    if capabilities.response_format_mode == "json_schema":
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": schema_name,
                "strict": True,
                "schema": schema,
            },
        }
    else:
        body["response_format"] = {"type": "json_object"}
    return body


def parse_retry_after(header: str | None) -> float | None:
    if not header:
        return None
    stripped = header.strip()
    try:
        value = float(stripped)
        return value if value > 0 else None
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(stripped)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        delta = (when - datetime.now(UTC)).total_seconds()
        return delta if delta > 0 else None
    except TypeError, ValueError:
        return None


def raise_for_http_status(response: httpx.Response) -> None:
    status = response.status_code
    if status < 400:
        return
    if status == 408:
        raise LLMUnavailable("LLM request timeout (408)")
    if status == 429:
        retry_after = parse_retry_after(response.headers.get("retry-after"))
        raise LLMRateLimited("LLM rate limited (429)", retry_after_s=retry_after)
    if status == 401:
        raise LLMConfigError("LLM authentication failed (401)")
    if status == 403:
        raise LLMConfigError("LLM permission denied (403)")
    if status == 404:
        raise LLMConfigError("LLM deployment or endpoint not found (404)")
    if status in (500, 502, 503, 504) or status >= 500:
        raise LLMUnavailable(f"LLM upstream error ({status})")
    # Check 400 parameter mismatch without echoing raw body or credentials.
    if status == 400:
        detail = _safe_error_hint(response)
        if detail:
            raise LLMConfigError(f"LLM rejected request parameters (400): {detail}")
        raise LLMMalformedResponse("LLM rejected request (400)")
    raise LLMMalformedResponse(f"LLM rejected request ({status})")


def _safe_error_hint(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    err = body.get("error")
    if not isinstance(err, dict):
        return ""
    code = str(err.get("code") or "")
    param = str(err.get("param") or "")
    if code == "content_filter":
        return "content_filter"
    if param and param.replace("_", "").isalnum():
        return f"unsupported parameter '{param}'"
    if code in {"unsupported_value", "unsupported_parameter", "invalid_request_error"}:
        return code
    return ""


def parse_chat_response(
    response: httpx.Response,
    *,
    provider_name: str,
    fallback_model: str,
    elapsed_ms: int,
) -> LLMResponse:
    raise_for_http_status(response)
    try:
        envelope = response.json()
    except ValueError as exc:
        raise LLMMalformedResponse("LLM returned non-JSON HTTP body") from exc
    if not isinstance(envelope, dict):
        raise LLMMalformedResponse("LLM response envelope must be an object")

    choices = envelope.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMMalformedResponse("LLM response missing choices")
    choice0 = choices[0] if isinstance(choices[0], dict) else None
    if choice0 is None:
        raise LLMMalformedResponse("LLM choice entry must be an object")

    finish_reason = choice0.get("finish_reason")
    finish_str = str(finish_reason) if finish_reason is not None else None
    if finish_str == "content_filter":
        raise LLMMalformedResponse("LLM response blocked by content filter", content_filtered=True)

    message = choice0.get("message")
    if not isinstance(message, dict):
        raise LLMMalformedResponse("LLM choice missing message object")
    if message.get("refusal"):
        raise LLMMalformedResponse("LLM refused structured output", content_filtered=True)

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
    in_tok = out_tok = cached_tok = reasoning_tok = None
    if isinstance(usage, dict):
        raw_in = usage.get("prompt_tokens")
        raw_out = usage.get("completion_tokens")
        in_tok = raw_in if isinstance(raw_in, int) and raw_in >= 0 else None
        out_tok = raw_out if isinstance(raw_out, int) and raw_out >= 0 else None
        p_details = usage.get("prompt_tokens_details")
        if isinstance(p_details, dict):
            raw_cached = p_details.get("cached_tokens")
            cached_tok = raw_cached if isinstance(raw_cached, int) and raw_cached >= 0 else None
        c_details = usage.get("completion_tokens_details")
        if isinstance(c_details, dict):
            raw_reason = c_details.get("reasoning_tokens")
            reasoning_tok = raw_reason if isinstance(raw_reason, int) and raw_reason >= 0 else None

    return LLMResponse(
        data=parsed,
        provider=provider_name,
        model=str(envelope.get("model") or fallback_model),
        latency_ms=elapsed_ms,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cached_tokens=cached_tok,
        reasoning_tokens=reasoning_tok,
        finish_reason=finish_str,
    )
