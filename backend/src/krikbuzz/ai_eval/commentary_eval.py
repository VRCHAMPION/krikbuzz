"""Opt-in commentary evaluation runner against a synthetic delivery dataset."""

import json
import math
import statistics
import time
from pathlib import Path
from typing import Any

from krikbuzz.app.commentary.worker import COMMENTARY_BATCH_SCHEMA, COMMENTARY_SYSTEM_PROMPT
from krikbuzz.domain.commentary import build_commentary_input, validate_batch_response
from krikbuzz.infra.llm.base import LLMProvider


def load_commentary_dataset(path: Path) -> list[dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("Commentary dataset must be a JSON array")
    return raw


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return round(ordered[rank - 1], 1)


async def evaluate_commentary(
    deliveries: list[dict[str, Any]],
    provider: LLMProvider,
    *,
    batch_size: int = 4,
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    """Run deliveries in micro-batches and report validation, repetition, tokens, and latency."""
    eff_batch = max(1, min(batch_size, 12))
    generated = 0
    provider_errors = 0
    validation_failures = 0
    failure_reasons: dict[str, int] = {}
    texts: list[str] = []
    batch_sizes: list[int] = []
    latencies_ms: list[float] = []
    input_tokens = 0
    output_tokens = 0
    samples: list[dict[str, Any]] = []

    for i in range(0, len(deliveries), eff_batch):
        chunk = deliveries[i : i + eff_batch]
        facts_by_seq = {int(d["seq"]): build_commentary_input(d) for d in chunk}
        seqs = list(facts_by_seq.keys())
        batch_sizes.append(len(chunk))
        started = time.perf_counter()
        try:
            resp = await provider.generate_json(
                system_prompt=COMMENTARY_SYSTEM_PROMPT,
                user_payload=json.dumps(
                    [facts_by_seq[s] for s in seqs], separators=(",", ":"), ensure_ascii=False
                ),
                schema=COMMENTARY_BATCH_SCHEMA,
                schema_name="ball_commentary_batch",
                max_tokens=min(1024, 60 * len(chunk) + 48),
                temperature=0.3,
                timeout_s=timeout_s,
            )
        except Exception:
            provider_errors += len(chunk)
            continue

        latencies_ms.append((time.perf_counter() - started) * 1000)
        if resp.input_tokens is not None:
            input_tokens += resp.input_tokens
        if resp.output_tokens is not None:
            output_tokens += resp.output_tokens

        valid, invalid = validate_batch_response(resp.data, seqs, facts_by_seq)
        generated += len(valid)
        validation_failures += len(invalid)
        for reason in invalid.values():
            failure_reasons[reason] = failure_reasons.get(reason, 0) + 1
        for seq, line in valid.items():
            texts.append(line)
            if len(samples) < 10:
                samples.append({"seq": seq, "commentary": line})

    unique_count = len({t.lower() for t in texts})
    repetition_rate = round(1.0 - (unique_count / len(texts)), 4) if texts else 0.0
    avg_len = round(sum(len(t) for t in texts) / len(texts), 1) if texts else 0.0
    return {
        "provider": provider.name,
        "model": provider.model,
        "totalCases": len(deliveries),
        "generated": generated,
        "providerErrors": provider_errors,
        "validationFailures": validation_failures,
        "failureReasons": dict(sorted(failure_reasons.items())),
        "avgLengthChars": avg_len,
        "repetitionRate": repetition_rate,
        "avgBatchSize": round(statistics.mean(batch_sizes), 2) if batch_sizes else 0.0,
        "latencyMs": {
            "avg": round(statistics.mean(latencies_ms), 1) if latencies_ms else None,
            "p95": _p95(latencies_ms),
        },
        "tokens": {"input": input_tokens, "output": output_tokens},
        "samples": samples,
    }
