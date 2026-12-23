"""Offline simulation check: play many seeded matches and report what came out.

    $env:PYTHONPATH = "src"
    uv run python -m krikbuzz.domain.cricket.verify --matches 1000 --seed 2026

Needs no services. Invariants are checked on every delivery (cheap pass) and against the
delivery log after every over and innings (deep pass). Figures are measured, not assumed.
"""

import argparse
import json
import statistics
import time
from dataclasses import dataclass, field

from krikbuzz.domain.cricket.engine import start_match
from krikbuzz.domain.cricket.errors import InvariantViolation
from krikbuzz.domain.cricket.events import InningsCompleted, OverCompleted
from krikbuzz.domain.cricket.generation import make_cycle_setup, simulate_step
from krikbuzz.domain.cricket.invariants import check_invariants
from krikbuzz.domain.cricket.state import MatchStatus, ResultType


@dataclass
class Tally:
    matches: int = 0
    failed: int = 0
    invalid: int = 0
    attempts: int = 0
    legal: int = 0
    wides: int = 0
    no_balls: int = 0
    fours: int = 0
    sixes: int = 0
    first_scores: list[int] = field(default_factory=list)
    second_scores: list[int] = field(default_factory=list)
    wickets: list[int] = field(default_factory=list)
    all_out: int = 0
    innings: int = 0
    chase_wins: int = 0
    ties: int = 0
    defend_wins: int = 0


def _play(tally: Tally, root_seed: int, cycle_no: int) -> None:
    state = start_match(make_cycle_setup(cycle_no, root_seed)).state
    while state.status is MatchStatus.LIVE:
        step = simulate_step(state)
        state = step.state
        d = step.delivery
        assert d is not None
        tally.attempts += 1
        tally.legal += int(d.is_legal)
        tally.wides += int(d.outcome.extra.value == "wide")
        tally.no_balls += int(d.outcome.extra.value == "no_ball")
        if d.outcome.is_bat_boundary:
            tally.fours += int(d.outcome.boundary == 4)
            tally.sixes += int(d.outcome.boundary == 6)
        if any(isinstance(e, OverCompleted | InningsCompleted) for e in step.events):
            check_invariants(state, deep=True)
    check_invariants(state, deep=True)

    first, second = state.innings
    tally.first_scores.append(first.runs)
    tally.second_scores.append(second.runs)
    for inn in state.innings:
        tally.innings += 1
        tally.wickets.append(inn.wickets)
        tally.all_out += int(inn.wickets == 10)
    result = state.result
    assert result is not None
    tally.chase_wins += int(result.type is ResultType.WIN_BY_WICKETS)
    tally.defend_wins += int(result.type is ResultType.WIN_BY_RUNS)
    tally.ties += int(result.type is ResultType.TIE)
    tally.matches += 1


def run(matches: int, root_seed: int) -> dict[str, object]:
    tally = Tally()
    started = time.perf_counter()
    for i in range(matches):
        try:
            _play(tally, root_seed, i + 1)
        except InvariantViolation:
            tally.invalid += 1
        except Exception:
            tally.failed += 1
    elapsed = time.perf_counter() - started

    def pct(n: int, d: int) -> float:
        return round(100 * n / d, 2) if d else 0.0

    f = tally.first_scores
    done = tally.matches
    return {
        "matches_requested": matches,
        "matches_completed": done,
        "failed_simulations": tally.failed,
        "invalid_state_count": tally.invalid,
        "total_deliveries": tally.attempts,
        "avg_legal_deliveries_per_innings": round(tally.legal / tally.innings, 1)
        if tally.innings
        else 0,
        "first_innings_avg": round(statistics.fmean(f), 1) if f else None,
        "first_innings_median": statistics.median(f) if f else None,
        "first_innings_stdev": round(statistics.pstdev(f), 1) if f else None,
        "first_innings_min": min(f) if f else None,
        "first_innings_max": max(f) if f else None,
        "second_innings_avg": round(statistics.fmean(tally.second_scores), 1) if f else None,
        "avg_wickets_per_innings": round(statistics.fmean(tally.wickets), 2) if f else None,
        "innings_all_out_pct": pct(tally.all_out, tally.innings),
        "chase_success_pct": pct(tally.chase_wins, done),
        "tied_match_pct": pct(tally.ties, done),
        "wide_pct_of_deliveries": pct(tally.wides, tally.attempts),
        "no_ball_pct_of_deliveries": pct(tally.no_balls, tally.attempts),
        "four_pct_of_legal_balls": pct(tally.fours, tally.legal),
        "six_pct_of_legal_balls": pct(tally.sixes, tally.legal),
        "elapsed_seconds": round(elapsed, 1),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Simulate seeded T20 matches and report results.")
    parser.add_argument("--matches", type=int, default=1000)
    parser.add_argument(
        "--seed", type=int, default=2026, help="root seed; each match derives its own"
    )
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)
    report = run(args.matches, args.seed)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        width = max(len(k) for k in report)
        for key, value in report.items():
            print(f"{key:<{width}}  {value}")
    return 1 if report["failed_simulations"] or report["invalid_state_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
