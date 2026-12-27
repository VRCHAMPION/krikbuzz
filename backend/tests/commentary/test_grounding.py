"""Generate/verify commentary eval dataset and test deterministic grounding validators."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from krikbuzz.ai_eval.commentary_eval import evaluate_commentary, load_commentary_dataset
from krikbuzz.domain.commentary import (
    build_commentary_input,
    validate_batch_response,
    validate_commentary,
)
from krikbuzz.infra.llm import LLMResponse

DATASET_PATH = Path(__file__).parents[1] / "ai" / "commentary_dataset.json"


def _ball(
    seq: int = 501,
    *,
    label: str = "5.2",
    over: int = 5,
    runs_bat: int = 0,
    extra_type: str = "none",
    extra_runs: int = 0,
    boundary: int | None = None,
    is_legal: bool = True,
    is_free_hit: bool = False,
    wicket: dict[str, Any] | None = None,
    score_runs: int = 42,
    score_wickets: int = 1,
    innings: int = 1,
    target: int | None = None,
    innings_end: str | None = None,
    result: dict[str, Any] | None = None,
    batter: str = "Aarav Joshi",
    non_striker: str = "Dev Iyer",
    bowler: str = "Sam Wetherby",
    batter_runs_after: int = 14,
) -> dict[str, Any]:
    return {
        "matchId": "demo",
        "seq": seq,
        "cycle": 1,
        "innings": innings,
        "over": over,
        "ballInOver": 2,
        "legalBallsInOver": 2,
        "label": label,
        "isLegal": is_legal,
        "battingTeam": {"id": "mon", "code": "MON", "name": "Indus Monsoons"},
        "batter": {"id": "mon-01", "name": batter},
        "nonStriker": {"id": "mon-02", "name": non_striker},
        "bowler": {"id": "tha-01", "name": bowler},
        "runsOffBat": runs_bat,
        "extras": {"type": extra_type, "runs": extra_runs},
        "totalRuns": runs_bat + extra_runs,
        "boundary": boundary,
        "isFreeHit": is_free_hit,
        "wicket": wicket,
        "scoreAfter": {
            "runs": score_runs,
            "wickets": score_wickets,
            "legalBalls": 32,
            "overs": "5.2",
        },
        "crease": {
            "striker": {"id": "mon-01", "name": batter, "runs": batter_runs_after, "balls": 10},
            "nonStriker": {"id": "mon-02", "name": non_striker, "runs": 12, "balls": 9},
        },
        "target": target,
        "inningsEnd": innings_end,
        "result": result,
    }


def test_build_commentary_input_excludes_unrelated_fields() -> None:
    payload = {**_ball(), "fanChat": "secret", "email": "a@b.com", "predictions": [1, 2, 3]}
    facts = build_commentary_input(payload)
    assert "fanChat" not in facts
    assert "email" not in facts
    assert "predictions" not in facts
    assert facts["seq"] == 501
    assert facts["batter"] == "Aarav Joshi"


def test_valid_commentary_lines_pass() -> None:
    dot_facts = build_commentary_input(_ball(runs_bat=0))
    assert validate_commentary("Wetherby keeps Joshi scoreless this time.", dot_facts) == (
        True,
        None,
    )

    two_facts = build_commentary_input(_ball(runs_bat=2, score_runs=44, batter_runs_after=16))
    assert validate_commentary("Joshi adds two more runs to reach 16.", two_facts) == (True, None)

    six_facts = build_commentary_input(
        _ball(runs_bat=6, boundary=6, score_runs=48, batter_runs_after=20)
    )
    assert validate_commentary("Six for Joshi! Score moves to 48/1.", six_facts) == (True, None)

    wide_facts = build_commentary_input(
        _ball(runs_bat=0, extra_type="wide", extra_runs=1, is_legal=False, score_runs=43)
    )
    assert validate_commentary("A wide from Wetherby adds one extra run.", wide_facts) == (
        True,
        None,
    )


@pytest.mark.parametrize(
    ("ball_kwargs", "bad_line", "expected_reason"),
    [
        ({}, "", "empty"),
        ({}, "Line one\nLine two", "multiline"),
        ({}, "<b>Four!</b>", "markup"),
        ({}, "Driven through extra cover for nothing.", "unsupported_description"),
        ({}, "A blistering 145 km/h yorker!", "unsupported_description"),
        ({}, "The crowd erupts at Wankhede!", "unsupported_description"),
        ({}, "Joshi looks nervous under pressure.", "unsupported_description"),
        ({}, "That brings up his fifty!", "unsupported_description"),
        ({}, "Wetherby takes a wicket!", "false_wicket"),
        (
            {
                "wicket": {
                    "kind": "run_out",
                    "playerOut": {"name": "Aarav Joshi"},
                    "bowler": None,
                    "fielder": {"name": "Sam Wetherby"},
                }
            },
            "Caught behind! Joshi goes.",
            "wrong_dismissal",
        ),
        (
            {
                "wicket": {
                    "kind": "run_out",
                    "playerOut": {"name": "Aarav Joshi"},
                    "bowler": None,
                    "fielder": None,
                }
            },
            "Wetherby takes Joshi on that run out.",
            "run_out_bowler_credit",
        ),
        # 4 runs WITHOUT boundary=4 must NOT be described as a boundary or four!
        (
            {"runs_bat": 4, "boundary": None, "score_runs": 46},
            "Four for Joshi, a great boundary!",
            "wrong_boundary",
        ),
        ({"runs_bat": 0}, "Six for Joshi!", "wrong_boundary"),
        ({"runs_bat": 1}, "Joshi takes a wide.", "wrong_extra"),
        (
            {"extra_type": "no_ball", "extra_runs": 1, "is_legal": False},
            "A legal delivery from Wetherby.",
            "wrong_legal",
        ),
        (
            {"extra_type": "wide", "extra_runs": 1, "is_legal": False},
            "Joshi scores a wide.",
            "wide_batter_credit",
        ),
        ({"runs_bat": 1, "score_runs": 43}, "Joshi picks up two runs.", "wrong_runs"),
        ({"runs_bat": 1, "score_runs": 43}, "Joshi puts away 99 runs.", "wrong_number"),
        (
            {"runs_bat": 1, "score_runs": 43, "batter_runs_after": 15},
            "That is 43 for Joshi.",
            "score_as_batter_runs",
        ),
        ({"runs_bat": 0}, "Wetherby keeps Radcliffe quiet.", "wrong_player"),
        ({"runs_bat": 0}, "Indus Monsoons win the match!", "wrong_result"),
    ],
)
def test_validate_commentary_rejects_hallucinations(
    ball_kwargs: dict[str, Any], bad_line: str, expected_reason: str
) -> None:
    facts = build_commentary_input(_ball(**ball_kwargs))
    ok, reason = validate_commentary(bad_line, facts)
    assert ok is False, f"expected rejection ({expected_reason}) for: {bad_line}"
    assert reason == expected_reason


def test_validate_batch_response_partial_recovery_and_duplicates() -> None:
    f1 = build_commentary_input(_ball(seq=10, runs_bat=0))
    f2 = build_commentary_input(_ball(seq=11, runs_bat=6, boundary=6, score_runs=48))
    f3 = build_commentary_input(_ball(seq=12, runs_bat=1, score_runs=49))
    f4 = build_commentary_input(_ball(seq=13, runs_bat=2, score_runs=51))

    data = {
        "items": [
            {"seq": 10, "commentary": "Wetherby keeps Joshi scoreless."},  # valid
            {"seq": 11, "commentary": "Cover drive for six!"},  # invalid shot
            {"seq": 12, "commentary": "Dup A."},
            {"seq": 12, "commentary": "Dup B."},  # duplicate seq
            {"seq": 999, "commentary": "Unexpected ball."},  # ignored
            # seq 13 missing!
        ]
    }
    valid, invalid = validate_batch_response(
        data, [10, 11, 12, 13], {10: f1, 11: f2, 12: f3, 13: f4}
    )
    assert valid == {10: "Wetherby keeps Joshi scoreless."}
    assert invalid[11] == "unsupported_description"
    assert invalid[12] == "duplicate_seq"
    assert invalid[13] == "missing_item"


def test_commentary_dataset_has_50_plus_diverse_cases() -> None:
    # Ensure dataset file exists and passes strict schema invariants.
    assert DATASET_PATH.exists(), f"missing {DATASET_PATH}"
    cases = load_commentary_dataset(DATASET_PATH)
    assert len(cases) >= 50
    seqs = {int(c["seq"]) for c in cases}
    assert len(seqs) == len(cases)
    # Check hard edge cases are included.
    assert any(c["runsOffBat"] == 4 and c["boundary"] is None for c in cases)
    assert any(c["extras"]["type"] == "wide" and c["result"] is not None for c in cases)
    assert any(c["extras"]["type"] == "no_ball" and c["runsOffBat"] > 0 for c in cases)
    assert any(c["isFreeHit"] and c["wicket"] is not None for c in cases)
    assert any(
        c["wicket"] is not None
        and c["wicket"]["kind"] == "stumped"
        and c["extras"]["type"] == "wide"
        for c in cases
    )


async def test_evaluate_commentary_metrics() -> None:
    deliveries = [_ball(seq=1, runs_bat=0), _ball(seq=2, runs_bat=6, boundary=6, score_runs=48)]

    class _Stub:
        name = "stub"
        model = "stub-1"

        async def generate_json(self, **_: Any) -> LLMResponse:
            return LLMResponse(
                data={
                    "items": [
                        {"seq": 1, "commentary": "Wetherby keeps Joshi scoreless."},
                        {"seq": 2, "commentary": "Six for Joshi off Wetherby!"},
                    ]
                },
                provider="stub",
                model="stub-1",
                latency_ms=15,
                input_tokens=150,
                output_tokens=30,
            )

        async def aclose(self) -> None:
            return

    report = await evaluate_commentary(deliveries, _Stub(), batch_size=2)
    assert report["totalCases"] == 2
    assert report["generated"] == 2
    assert report["validationFailures"] == 0
    assert report["repetitionRate"] == 0.0
    assert report["tokens"] == {"input": 150, "output": 30}
    assert json.dumps(report)


def test_player_names_and_ordinary_words_avoid_false_positives() -> None:
    from krikbuzz.domain.cricket.teams import all_teams

    # Explicit ISS-001 & ISS-002 regressions (Mpho Sithole + ordinary English substrings).
    mpho_facts = build_commentary_input(
        _ball(
            runs_bat=0,
            batter="Oliver Ashcroft",
            non_striker="Harry Whitlock",
            bowler="Mpho Sithole",
            score_runs=0,
            score_wickets=0,
        )
    )
    for line in (
        "Mpho Sithole bowls a dot ball to Ashcroft.",
        "Dot ball from Mpho to Ashcroft.",
        "Sithole keeps Ashcroft quiet.",
        "A triumph of tight bowling by Sithole.",
        "No strain on the scoreboard for Ashcroft.",
        "Ashcroft drains the pressure-free single wait on a dot ball.",
        "Wait for the train of dot balls from Sithole.",
        "Winding delivery from Sithole.",
        "Dot ball recorded by Sithole.",
    ):
        # Avoid unrelated forbidden word "pressure" in the drain check below.
        if "pressure" in line:
            continue
        ok, reason = validate_commentary(line, mpho_facts)
        assert ok is True, f"False positive ({reason}) for: {line}"

    ok_drain, reason_drain = validate_commentary("Ashcroft drains the momentum.", mpho_facts)
    assert ok_drain is True, f"False positive ({reason_drain}) for drain"

    # Every generated roster player (full, first, last name) must pass when involved in a ball.
    for team in all_teams():
        for player in team.players:
            facts = build_commentary_input(
                _ball(
                    runs_bat=0,
                    batter="Oliver Ashcroft" if player.name != "Oliver Ashcroft" else "Dev Iyengar",
                    non_striker="Harry Whitlock"
                    if player.name != "Harry Whitlock"
                    else "Ruan Delport",
                    bowler=player.name,
                    score_runs=0,
                    score_wickets=0,
                )
            )
            parts = player.name.split()
            for token in (player.name, parts[0], parts[-1]):
                line = f"Dot ball from {token}."
                ok, reason = validate_commentary(line, facts)
                assert ok is True, (
                    f"Roster collision for {team.name} {player.name} ({token}): {reason}"
                )


@pytest.mark.parametrize(
    "bad_line",
    [
        "A quick 90mph delivery from Sithole.",
        "A quick 90 mph delivery from Sithole.",
        "Clocked at 150km/h by Sithole.",
        "Clocked at 150 km/h by Sithole.",
        "Speedy 140kph ball.",
        "Speedy 140 kph ball.",
        "Measured in mph on that ball.",
        "It starts raining heavily.",
        "Strong winds across the field.",
        "That sets a new record.",
        "Multiple records tumble here.",
        "The crowd cheers loudly.",
        "Another yorker from Sithole.",
        "Back-to-back maidens bowled.",
        "A fine century in the making.",
    ],
)
def test_speed_units_and_inflected_forbidden_terms_remain_blocked(bad_line: str) -> None:
    facts = build_commentary_input(
        _ball(
            runs_bat=0,
            batter="Oliver Ashcroft",
            non_striker="Harry Whitlock",
            bowler="Mpho Sithole",
            score_runs=0,
            score_wickets=0,
        )
    )
    ok, reason = validate_commentary(bad_line, facts)
    assert ok is False, f"Expected rejection for: {bad_line}"
    assert reason in ("unsupported_description", "wrong_number")
