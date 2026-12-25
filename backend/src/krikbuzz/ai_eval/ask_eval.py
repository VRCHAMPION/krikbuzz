"""Opt-in Ask the Match evaluation runner over deterministic match fixtures."""

from __future__ import annotations

import json
import math
import statistics
import time
from pathlib import Path
from typing import Any

from krikbuzz.app.ask.service import INTENT_SYSTEM_PROMPT
from krikbuzz.domain.ask import (
    INTENT_SCHEMA,
    BallFactRow,
    MatchSnapshot,
    compute_answer,
    parse_question_fallback,
    validate_parsed_intent,
)
from krikbuzz.domain.cricket.engine import start_match
from krikbuzz.domain.cricket.generation import make_cycle_setup, simulate_step
from krikbuzz.infra.llm.base import LLMProvider


def load_ask_dataset(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Ask evaluation dataset must be a JSON array")
    return data


def build_fixture_snapshots(root_seed: int = 2026) -> dict[str, MatchSnapshot]:
    """Build reproducible deterministic match states for Ask evaluation."""
    setup = make_cycle_setup(1, root_seed)
    state = start_match(setup).state
    snapshots: dict[str, MatchSnapshot] = {}
    balls: list[BallFactRow] = []

    def snap(key: str) -> MatchSnapshot:
        return MatchSnapshot(
            match_id="demo",
            cycle_no=1,
            cycle_first_seq=1,
            as_of_seq=len(balls),
            last_ball_label=balls[-1].label if balls else None,
            state=state,
            balls=tuple(balls),
        )

    snapshots["pre_first_ball"] = snap("pre_first_ball")
    seq = 0
    while state.status.value != "completed" and seq < 320:
        step = simulate_step(state)
        state = step.state
        delivery = step.delivery
        if delivery is None:
            continue
        seq += 1
        inn = state.innings[delivery.innings - 1]
        balls.append(
            BallFactRow(
                seq=seq,
                innings=delivery.innings,
                over_no=delivery.over_no,
                is_legal=delivery.is_legal,
                runs_bat=delivery.outcome.bat_runs,
                extra_type=delivery.outcome.extra.value,
                extra_runs=delivery.outcome.extra_runs,
                total_runs=delivery.total_runs,
                boundary=delivery.outcome.boundary,
                wicket_kind=(
                    delivery.outcome.wicket.kind.value if delivery.outcome.wicket else None
                ),
                player_out_id=delivery.dismissed_id,
                batter_id=delivery.striker_id,
                non_striker_id=delivery.non_striker_id,
                bowler_id=delivery.bowler_id,
                score_runs=inn.runs,
                score_wickets=inn.wickets,
                label=delivery.label,
            )
        )
        if seq == 45:
            snapshots["mid_first_innings"] = snap("mid_first_innings")
        if (
            len(state.innings) == 2
            and state.innings[1].legal_balls == 60
            and "late_chase" not in snapshots
        ):
            snapshots["late_chase"] = snap("late_chase")

    snapshots["completed_match"] = snap("completed_match")
    if "late_chase" not in snapshots:
        snapshots["late_chase"] = snapshots["completed_match"]
    return snapshots


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return round(ordered[rank - 1], 1)


async def evaluate_ask(
    cases: list[dict[str, Any]],
    provider: LLMProvider | None,
    *,
    timeout_s: float = 5.0,
    max_tokens: int = 256,
    use_fallback_only: bool = False,
) -> dict[str, Any]:
    """Evaluate intent accuracy, refusal rates, latency, and token usage."""
    fixtures = build_fixture_snapshots()
    intent_correct = 0
    entity_checked = 0
    entity_correct = 0
    refusal_expected = 0
    refusal_correct = 0
    false_refusals = 0
    unsupported_accepted = 0
    provider_errors = 0
    latencies_ms: list[float] = []
    input_tokens = 0
    output_tokens = 0
    provider_calls = 0

    for case in cases:
        snap = fixtures[case["fixture"]]
        question = str(case["question"])
        exp_intent = str(case["expectedIntent"])
        exp_kind = str(case.get("expectedKind", "answer"))
        t0 = time.perf_counter()

        try:
            if use_fallback_only or provider is None:
                parsed = parse_question_fallback(question, snap.state)
            else:
                provider_calls += 1
                setup = snap.state.setup
                payload = json.dumps(
                    {
                        "question": question,
                        "match": {
                            "cycle": snap.cycle_no,
                            "innings": snap.state.current_innings.number,
                            "teams": [
                                {"code": setup.team_a.code, "name": setup.team_a.name},
                                {"code": setup.team_b.code, "name": setup.team_b.name},
                            ],
                            "players": [
                                p.name for p in (*setup.team_a.players, *setup.team_b.players)
                            ],
                        },
                    },
                    separators=(",", ":"),
                    ensure_ascii=False,
                )
                resp = await provider.generate_json(
                    system_prompt=INTENT_SYSTEM_PROMPT,
                    user_payload=payload,
                    schema=INTENT_SCHEMA,
                    schema_name="ask_match_intent",
                    max_tokens=max_tokens,
                    temperature=0.0,
                    timeout_s=timeout_s,
                )
                input_tokens += resp.input_tokens or 0
                output_tokens += resp.output_tokens or 0
                parsed = validate_parsed_intent(resp.data)
        except Exception:
            provider_errors += 1
            continue

        ans = compute_answer(snap, parsed)
        latencies_ms.append((time.perf_counter() - t0) * 1000)

        if parsed.intent.value == exp_intent:
            intent_correct += 1
        if case.get("expectedEntity"):
            entity_checked += 1
            exp_e = str(case["expectedEntity"]).lower()
            got_e = f"{parsed.player or ''} {parsed.team or ''} {ans.answer}".lower()
            if exp_e in got_e:
                entity_correct += 1

        if exp_kind == "refusal":
            refusal_expected += 1
            if ans.kind == "refusal":
                refusal_correct += 1
            else:
                unsupported_accepted += 1
        elif ans.kind == "refusal":
            false_refusals += 1

    total = len(cases)
    evaluated = max(1, total - provider_errors)
    return {
        "mode": "fallback_only" if (use_fallback_only or provider is None) else "llm_intent",
        "totalCases": total,
        "providerErrors": provider_errors,
        "intentAccuracy": round(intent_correct / evaluated, 3),
        "entityAccuracy": round(entity_correct / entity_checked, 3) if entity_checked else None,
        "correctRefusalRate": (
            round(refusal_correct / refusal_expected, 3) if refusal_expected else None
        ),
        "incorrectRefusals": false_refusals,
        "unsupportedAccepted": unsupported_accepted,
        "medianLatencyMs": round(statistics.median(latencies_ms), 1) if latencies_ms else None,
        "p95LatencyMs": _p95(latencies_ms),
        "avgProviderCallsPerQuestion": round(provider_calls / total, 2) if total else 0.0,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }
