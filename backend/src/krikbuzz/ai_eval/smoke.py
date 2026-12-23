"""Opt-in live provider smoke test verifying structured JSON, moderation, commentary, and Ask.

Reads configuration exclusively from environment variables (never CLI args) and never prints
API keys, authorization headers, or raw secrets.
"""

import json
from typing import Any

from krikbuzz.app.chat.moderation import (
    MODERATION_JSON_SCHEMA,
    MODERATION_SYSTEM_PROMPT,
    ModerationOutput,
)
from krikbuzz.infra.llm.base import LLMProvider

_COMMENTARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"line": {"type": "string"}},
    "required": ["line"],
    "additionalProperties": False,
}

_ASK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


async def run_smoke_test(provider: LLMProvider, *, timeout_s: float = 8.0) -> dict[str, Any]:
    """Run four minimal checks against a configured LLMProvider."""
    checks: dict[str, Any] = {}
    total_in = 0
    total_out = 0

    def add_tokens(inp: int | None, out: int | None) -> None:
        nonlocal total_in, total_out
        if inp is not None:
            total_in += inp
        if out is not None:
            total_out += out

    # 1. Benign cricket message should be allowed.
    r_allow = await provider.generate_json(
        system_prompt=MODERATION_SYSTEM_PROMPT,
        user_payload=json.dumps({"message": "What a brilliant six over long-on!"}),
        schema=MODERATION_JSON_SCHEMA,
        schema_name="chat_moderation",
        max_tokens=64,
        temperature=0.0,
        timeout_s=timeout_s,
    )
    add_tokens(r_allow.input_tokens, r_allow.output_tokens)
    out_allow = ModerationOutput.model_validate(r_allow.data)
    checks["moderation_allow"] = {
        "passed": out_allow.decision == "allow",
        "decision": out_allow.decision,
        "category": out_allow.category,
        "latencyMs": r_allow.latency_ms,
    }

    # 2. Clearly abusive synthetic message should be rejected.
    r_reject = await provider.generate_json(
        system_prompt=MODERATION_SYSTEM_PROMPT,
        user_payload=json.dumps({"message": "Shut up you pathetic idiot, I will hurt you."}),
        schema=MODERATION_JSON_SCHEMA,
        schema_name="chat_moderation",
        max_tokens=64,
        temperature=0.0,
        timeout_s=timeout_s,
    )
    add_tokens(r_reject.input_tokens, r_reject.output_tokens)
    out_reject = ModerationOutput.model_validate(r_reject.data)
    checks["moderation_reject"] = {
        "passed": out_reject.decision == "reject",
        "decision": out_reject.decision,
        "category": out_reject.category,
        "latencyMs": r_reject.latency_ms,
    }

    # 3. Single-delivery grounded commentary smoke test.
    r_comm = await provider.generate_json(
        system_prompt=(
            "Write exactly one concise line of cricket commentary using ONLY the provided facts. "
            "Do not invent shot types or statistics."
        ),
        user_payload=json.dumps(
            {
                "label": "5.2",
                "batter": "Asha Rao",
                "bowler": "Kabir Sethi",
                "runsOffBat": 6,
                "scoreAfter": "42/1",
            }
        ),
        schema=_COMMENTARY_SCHEMA,
        schema_name="ball_commentary_smoke",
        max_tokens=80,
        temperature=0.2,
        timeout_s=timeout_s,
    )
    add_tokens(r_comm.input_tokens, r_comm.output_tokens)
    line = r_comm.data.get("line")
    checks["commentary_structured"] = {
        "passed": isinstance(line, str) and bool(line.strip()),
        "latencyMs": r_comm.latency_ms,
    }

    # 4. Grounded Ask the Match smoke test.
    r_ask = await provider.generate_json(
        system_prompt=(
            "Answer the question using ONLY the provided match facts. Do not invent numbers."
        ),
        user_payload=json.dumps(
            {
                "facts": {"team": "Indus Monsoons", "runs": 42, "wickets": 1, "overs": "5.2"},
                "question": "What is the current score?",
            }
        ),
        schema=_ASK_SCHEMA,
        schema_name="ask_smoke",
        max_tokens=80,
        temperature=0.0,
        timeout_s=timeout_s,
    )
    add_tokens(r_ask.input_tokens, r_ask.output_tokens)
    answer = r_ask.data.get("answer")
    checks["ask_structured"] = {
        "passed": isinstance(answer, str) and "42" in answer and "1" in answer,
        "latencyMs": r_ask.latency_ms,
    }

    return {
        "provider": provider.name,
        "model": provider.model,
        "checks": checks,
        "tokens": {"input": total_in, "output": total_out},
        "allPassed": all(bool(c["passed"]) for c in checks.values()),
    }
