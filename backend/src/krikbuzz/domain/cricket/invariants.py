"""Consistency rules that must hold after every delivery.

``check_invariants`` runs a cheap pass (sums over the 11 batters and a handful of bowlers) on
every delivery. ``deep=True`` additionally re-derives every figure from the delivery log,
which is an independent second calculation used by tests and the verification command.
"""

from collections import defaultdict

from krikbuzz.domain.cricket.deliveries import EndReason, Extra
from krikbuzz.domain.cricket.errors import InvariantViolation
from krikbuzz.domain.cricket.state import (
    MAX_BOWLER_OVERS,
    MAX_LEGAL_BALLS,
    MAX_WICKETS,
    BatterStatus,
    InningsState,
    MatchState,
    MatchStatus,
)

LEGAL_PER_OVER = 6


def _shallow(inn: InningsState) -> list[str]:
    p: list[str] = []
    tag = f"innings {inn.number}"
    counters = {
        "runs": inn.runs, "wickets": inn.wickets, "legal balls": inn.legal_balls,
        "attempts": inn.attempts, "over attempts": inn.over_attempts,
        "over legal": inn.over_legal, "over runs": inn.over_runs,
    }  # fmt: skip
    for name, value in counters.items():
        if value < 0:
            p.append(f"{tag}: {name} is negative ({value})")
    if inn.wickets > MAX_WICKETS:
        p.append(f"{tag}: {inn.wickets} wickets")
    if inn.legal_balls > MAX_LEGAL_BALLS:
        p.append(f"{tag}: {inn.legal_balls} legal balls")
    if inn.attempts < inn.legal_balls:
        p.append(f"{tag}: fewer attempts than legal balls")

    batter_runs = sum(b.runs for b in inn.batters)
    if inn.runs != batter_runs + inn.extras.total:
        p.append(
            f"{tag}: team runs {inn.runs} != batters {batter_runs} + extras {inn.extras.total}"
        )
    if sum(b.runs for b in inn.bowlers) + inn.extras.byes + inn.extras.leg_byes != inn.runs:
        p.append(f"{tag}: bowler runs plus byes and leg-byes do not equal team runs")
    if sum(b.legal_balls for b in inn.bowlers) != inn.legal_balls:
        p.append(f"{tag}: bowler legal balls do not add up to the innings total")
    if sum(b.balls for b in inn.batters) != inn.legal_balls + inn.extras.no_balls:
        p.append(f"{tag}: balls faced != legal balls + no-balls")
    for b in inn.bowlers:
        if b.legal_balls > MAX_BOWLER_OVERS * LEGAL_PER_OVER:
            p.append(f"{tag}: bowler {b.player_id} bowled {b.legal_balls} legal balls")

    out = [b for b in inn.batters if b.status is BatterStatus.OUT]
    if len(out) != inn.wickets:
        p.append(f"{tag}: {len(out)} dismissed batters but {inn.wickets} wickets")
    if any(b.dismissal is None for b in out):
        p.append(f"{tag}: a dismissed batter has no dismissal details")
    credited = sum(1 for b in out if b.dismissal is not None and b.dismissal.bowler_id is not None)
    if credited != sum(b.wickets for b in inn.bowlers):
        p.append(f"{tag}: bowler wickets do not match credited dismissals")
    if len(inn.fall_of_wickets) != inn.wickets:
        p.append(f"{tag}: fall of wickets has {len(inn.fall_of_wickets)} entries")

    at_crease = [b.player_id for b in inn.batters if b.status is BatterStatus.AT_CREASE]
    if inn.ended is None:
        if inn.striker_id is None or inn.non_striker_id is None:
            p.append(f"{tag}: a batter is missing while the innings is live")
        elif inn.striker_id == inn.non_striker_id:
            p.append(f"{tag}: striker and non-striker are the same player")
        elif sorted(at_crease) != sorted([inn.striker_id, inn.non_striker_id]):
            p.append(f"{tag}: batters at the crease do not match striker and non-striker")
        if not 0 <= inn.over_legal < LEGAL_PER_OVER:
            p.append(f"{tag}: over progress {inn.over_legal} out of range")
    elif at_crease:
        p.append(f"{tag}: batters still at the crease after the innings ended")

    if sum(o.legal_balls for o in inn.overs) + inn.over_legal != inn.legal_balls:
        p.append(f"{tag}: over summaries do not add up to the legal ball count")
    if sum(o.runs for o in inn.overs) + inn.over_runs != inn.runs:
        p.append(f"{tag}: over totals do not add up to the team total")
    for first, second in zip(inn.overs, inn.overs[1:], strict=False):
        if first.complete and first.bowler_id == second.bowler_id:
            p.append(f"{tag}: bowler {first.bowler_id} bowled consecutive overs")
    if inn.current_bowler_id is not None and inn.current_bowler_id == inn.last_over_bowler_id:
        p.append(f"{tag}: the current bowler also bowled the previous over")

    if inn.target is not None:
        reached = inn.runs >= inn.target
        if reached != (inn.ended is EndReason.TARGET_REACHED):
            p.append(f"{tag}: target {inn.target} reached={reached} but ended={inn.ended}")
    return p


def _deep(inn: InningsState) -> list[str]:
    """Re-derive the innings from its deliveries."""
    p: list[str] = []
    tag = f"innings {inn.number}"
    ds = inn.deliveries
    if len(ds) != inn.attempts:
        p.append(f"{tag}: {len(ds)} recorded deliveries but {inn.attempts} attempts")
    runs = sum(d.total_runs for d in ds)
    legal = sum(1 for d in ds if d.is_legal)
    wickets = sum(1 for d in ds if d.outcome.wicket is not None)
    if (runs, legal, wickets) != (inn.runs, inn.legal_balls, inn.wickets):
        p.append(f"{tag}: deliveries give {runs}/{wickets} off {legal}, state has "
                 f"{inn.runs}/{inn.wickets} off {inn.legal_balls}")  # fmt: skip

    extra_runs: defaultdict[Extra, int] = defaultdict(int)
    bat: defaultdict[str, int] = defaultdict(int)
    faced: defaultdict[str, int] = defaultdict(int)
    bowled: defaultdict[str, int] = defaultdict(int)
    charged: defaultdict[str, int] = defaultdict(int)
    taken: defaultdict[str, int] = defaultdict(int)
    previous = 0
    for d in ds:
        extra_runs[d.outcome.extra] += d.outcome.extra_runs
        bat[d.striker_id] += d.outcome.bat_runs
        faced[d.striker_id] += int(d.outcome.faced_by_striker)
        bowled[d.bowler_id] += int(d.is_legal)
        charged[d.bowler_id] += d.outcome.bowler_runs
        w = d.outcome.wicket
        taken[d.bowler_id] += int(w is not None and w.credited_to_bowler)
        if d.runs_before != previous or d.runs_after != d.runs_before + d.total_runs:
            p.append(f"{tag}: score chain broken at {d.label}")
        previous = d.runs_after
        if d.innings_end is not None and d is not ds[-1]:
            p.append(f"{tag}: delivery after the innings ended")
    ex = inn.extras
    if (ex.wides, ex.no_balls, ex.byes, ex.leg_byes) != (
        extra_runs[Extra.WIDE], extra_runs[Extra.NO_BALL], extra_runs[Extra.BYE],
        extra_runs[Extra.LEG_BYE],
    ):  # fmt: skip
        p.append(f"{tag}: extras do not match the delivery log")
    for b in inn.batters:
        if (b.runs, b.balls) != (bat[b.player_id], faced[b.player_id]):
            p.append(f"{tag}: batter {b.player_id} figures do not match the delivery log")
    for bl in inn.bowlers:
        got = (bl.legal_balls, bl.runs, bl.wickets)
        want = (bowled[bl.player_id], charged[bl.player_id], taken[bl.player_id])
        if got != want:
            p.append(f"{tag}: bowler {bl.player_id} figures do not match the delivery log")

    per_over: dict[int, list[int]] = defaultdict(lambda: [0, 0])  # runs, legal
    for d in ds:
        per_over[d.over_no][0] += d.total_runs
        per_over[d.over_no][1] += int(d.is_legal)
    for o in inn.overs:
        if per_over[o.over_no] != [o.runs, o.legal_balls]:
            p.append(f"{tag}: over {o.over_no} summary does not match the delivery log")
    return p


def collect_violations(state: MatchState, *, deep: bool = False) -> list[str]:
    p: list[str] = []
    if not 1 <= len(state.innings) <= 2:
        return [f"a match has 1 or 2 innings, not {len(state.innings)}"]
    for inn in state.innings:
        p.extend(_shallow(inn))
        if deep:
            p.extend(_deep(inn))
    if sum(i.attempts for i in state.innings) != state.delivery_count:
        p.append("match delivery count does not equal the sum of innings attempts")
    if len(state.innings) == 2:
        first, second = state.innings
        if first.ended is None:
            p.append("the second innings exists but the first has not ended")
        if second.target != first.runs + 1:
            p.append(f"target {second.target} != first innings {first.runs} + 1")
    if state.status is MatchStatus.COMPLETED:
        if state.result is None or len(state.innings) != 2 or state.innings[-1].ended is None:
            p.append("a completed match needs two finished innings and a result")
    elif state.result is not None:
        p.append("a live match cannot have a result")
    return p


def check_invariants(state: MatchState, *, deep: bool = False) -> None:
    problems = collect_violations(state, deep=deep)
    if problems:
        raise InvariantViolation("; ".join(problems))
