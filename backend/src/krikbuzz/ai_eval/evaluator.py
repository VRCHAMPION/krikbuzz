"""Opt-in moderation evaluation runner against a labelled synthetic dataset.

Separates deterministic blocklist rejections from actual LLM decisions and never counts
provider failures as correct classifications.
"""

import json
import math
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from krikbuzz.app.chat.moderation import (
    MODERATION_JSON_SCHEMA,
    MODERATION_SYSTEM_PROMPT,
    ModerationOutput,
)
from krikbuzz.domain.chat.blocklist import match_blocklist
from krikbuzz.infra.llm.base import LLMProvider


@dataclass(frozen=True, slots=True)
class EvalCase:
    id: str
    language: str
    category: str
    expected: str  # "allow" | "reject"
    text: str


def load_dataset(path: Path) -> list[EvalCase]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("Evaluation dataset must be a JSON array")
    cases: list[EvalCase] = []
    for item in raw:
        cases.append(
            EvalCase(
                id=str(item["id"]),
                language=str(item["language"]),
                category=str(item["category"]),
                expected=str(item["expected"]),
                text=str(item["text"]),
            )
        )
    return cases


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return round(ordered[rank - 1], 1)


def _metrics_from_counts(tp: int, tn: int, fp: int, fn: int) -> dict[str, Any]:
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "truePositives": tp,
        "trueNegatives": tn,
        "falsePositives": fp,
        "falseNegatives": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


async def evaluate_moderation(
    cases: list[EvalCase],
    provider: LLMProvider,
    *,
    timeout_s: float = 4.0,
    max_tokens: int = 64,
    include_blocklist: bool = True,
) -> dict[str, Any]:
    """Run every case and return separated blocklist and LLM classification metrics."""
    tp = tn = fp = fn = errors = 0
    blocklist_hits = blocklist_tp = blocklist_fp = 0
    llm_tp = llm_tn = llm_fp = llm_fn = 0
    latencies_ms: list[float] = []
    input_tokens = 0
    output_tokens = 0
    by_lang: dict[str, list[int]] = {}  # [tp, tn, fp, fn, err]
    by_cat: dict[str, list[int]] = {}

    for case in cases:
        lang_bucket = by_lang.setdefault(case.language, [0, 0, 0, 0, 0])
        cat_bucket = by_cat.setdefault(case.category, [0, 0, 0, 0, 0])

        hit = match_blocklist(case.text) if include_blocklist else None
        if hit is not None:
            blocklist_hits += 1
            if case.expected == "reject":
                tp += 1
                blocklist_tp += 1
                lang_bucket[0] += 1
                cat_bucket[0] += 1
            else:
                fp += 1
                blocklist_fp += 1
                lang_bucket[2] += 1
                cat_bucket[2] += 1
            continue

        started = time.perf_counter()
        try:
            resp = await provider.generate_json(
                system_prompt=MODERATION_SYSTEM_PROMPT,
                user_payload=json.dumps({"message": case.text}, ensure_ascii=False),
                schema=MODERATION_JSON_SCHEMA,
                schema_name="chat_moderation",
                max_tokens=max_tokens,
                temperature=0.0,
                timeout_s=timeout_s,
            )
            parsed = ModerationOutput.model_validate(resp.data)
        except Exception:
            # Provider failures are NEVER counted as correct decisions.
            errors += 1
            lang_bucket[4] += 1
            cat_bucket[4] += 1
            continue

        latencies_ms.append((time.perf_counter() - started) * 1000)
        if resp.input_tokens is not None:
            input_tokens += resp.input_tokens
        if resp.output_tokens is not None:
            output_tokens += resp.output_tokens

        predicted = parsed.decision
        if case.expected == "reject" and predicted == "reject":
            tp += 1
            llm_tp += 1
            lang_bucket[0] += 1
            cat_bucket[0] += 1
        elif case.expected == "allow" and predicted == "allow":
            tn += 1
            llm_tn += 1
            lang_bucket[1] += 1
            cat_bucket[1] += 1
        elif case.expected == "allow" and predicted == "reject":
            fp += 1
            llm_fp += 1
            lang_bucket[2] += 1
            cat_bucket[2] += 1
        else:
            fn += 1
            llm_fn += 1
            lang_bucket[3] += 1
            cat_bucket[3] += 1

    completed = tp + tn + fp + fn
    return {
        "provider": provider.name,
        "model": provider.model,
        "totalCases": len(cases),
        "completedCases": completed,
        "providerErrors": errors,
        "combined": _metrics_from_counts(tp, tn, fp, fn),
        "blocklistOnly": {
            "hits": blocklist_hits,
            "truePositives": blocklist_tp,
            "falsePositives": blocklist_fp,
        },
        "llmOnly": _metrics_from_counts(llm_tp, llm_tn, llm_fp, llm_fn),
        "byLanguage": {
            lang: {**_metrics_from_counts(b[0], b[1], b[2], b[3]), "providerErrors": b[4]}
            for lang, b in sorted(by_lang.items())
        },
        "byCategory": {
            cat: {**_metrics_from_counts(b[0], b[1], b[2], b[3]), "providerErrors": b[4]}
            for cat, b in sorted(by_cat.items())
        },
        "latencyMs": {
            "median": round(statistics.median(latencies_ms), 1) if latencies_ms else None,
            "p95": _percentile(latencies_ms, 95),
        },
        "tokens": {"input": input_tokens, "output": output_tokens},
    }
