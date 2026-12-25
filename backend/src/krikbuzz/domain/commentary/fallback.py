"""Contextual, strictly grounded deterministic commentary for routine balls and fallbacks.

Rules:
- Derived exclusively from the authoritative delivery JSON (`build_commentary_input` fields).
- Never invents shots, directions, fielders, pitch, weather, speeds, crowd reactions, or milestones.
- Never credits the bowler with a run-out wicket.
- Never credits wide runs to the batter.
- Uses deterministic selection based on `(seq, total_runs)` for reproducible natural variety.
"""

from typing import Any


def is_priority_delivery(payload: dict[str, Any]) -> bool:
    """True for high-impact events that merit an LLM commentary request in `priority` mode."""
    if payload.get("wicket") is not None:
        return True
    if payload.get("boundary") in (4, 6):
        return True
    if payload.get("inningsEnd") is not None or payload.get("result") is not None:
        return True
    is_legal = bool(payload.get("isLegal", True))
    legal_in_over = payload.get("legalBallsInOver")
    if is_legal and legal_in_over == 6:
        return True
    target = payload.get("target")
    score = payload.get("scoreAfter")
    if isinstance(target, int) and isinstance(score, dict):
        runs = score.get("runs")
        legal_balls = score.get("legalBalls")
        if isinstance(runs, int) and isinstance(legal_balls, int):
            need = target - runs
            rem = 120 - legal_balls
            if need <= 18 or rem <= 12:
                return True
    return False


def _short_name(full: str) -> str:
    parts = full.strip().split()
    return parts[-1] if parts else full


def build_deterministic_commentary(facts: dict[str, Any]) -> str:
    """Produce one concise, natural, strictly factual line from validated delivery facts."""
    seq = int(facts.get("seq") or 0)
    batter = str(facts.get("batter") or "The batter")
    bowler = str(facts.get("bowler") or "The bowler")
    b_short = _short_name(batter)
    bw_short = _short_name(bowler)
    runs_bat = int(facts.get("runsOffBat") or 0)
    total_runs = int(facts.get("totalRuns") or 0)
    extra_type = str(facts.get("extraType") or "none")
    boundary = facts.get("boundary")
    wicket = facts.get("wicket")
    score = facts.get("scoreAfter") or {}
    s_runs = score.get("runs")
    s_wkts = score.get("wickets")
    s_overs = score.get("overs")
    score_tail = (
        f" Score moves to {s_runs}/{s_wkts}."
        if isinstance(s_runs, int) and isinstance(s_wkts, int)
        else ""
    )

    pick = seq % 3

    # Wickets take highest priority; never credit bowler on a run-out.
    if isinstance(wicket, dict):
        kind = str(wicket.get("kind") or "out").replace("_", " ")
        player_out = str(wicket.get("playerOut") or batter)
        if kind == "run out":
            return f"Wicket! {player_out} is run out.{score_tail}"
        if pick == 0:
            return f"Wicket! {bw_short} removes {player_out} ({kind}).{score_tail}"
        if pick == 1:
            return f"{player_out} departs {kind} off {bw_short}.{score_tail}"
        return f"Breakthrough for {bw_short}, {player_out} is out {kind}.{score_tail}"

    if boundary == 6:
        if pick == 0:
            return f"Six! {b_short} clears the rope off {bw_short}.{score_tail}"
        if pick == 1:
            return f"Maximum! {runs_bat} runs for {batter} against {bowler}.{score_tail}"
        return f"{b_short} strikes a six off {bw_short}.{score_tail}"

    if boundary == 4:
        if pick == 0:
            return f"Four! {b_short} adds a boundary off {bw_short}.{score_tail}"
        if pick == 1:
            return f"Boundary to {batter}, 4 runs off {bowler}.{score_tail}"
        return f"{b_short} collects four runs against {bw_short}.{score_tail}"

    if extra_type == "wide":
        if total_runs == 1:
            return f"Wide called against {bw_short}, 1 extra run added.{score_tail}"
        return f"Wide bowled by {bw_short}, {total_runs} extra runs conceded.{score_tail}"

    if extra_type == "no_ball":
        if runs_bat > 0:
            return (
                f"No-ball from {bw_short}; {b_short} scores {runs_bat}, "
                f"{total_runs} total.{score_tail}"
            )
        return f"No-ball called against {bw_short}, {total_runs} extra run added.{score_tail}"

    if extra_type == "leg_bye":
        return (
            f"{total_runs} leg-bye run{'s' if total_runs != 1 else ''} off {bw_short}.{score_tail}"
        )

    if extra_type == "bye":
        unit = "run" if total_runs == 1 else "runs"
        return f"{total_runs} bye {unit} taken off {bw_short}.{score_tail}"

    if total_runs == 0:
        if pick == 0:
            return f"Dot ball from {bw_short} to {b_short}."
        if pick == 1:
            return f"No run taken as {b_short} faces {bw_short}."
        return (
            f"{bw_short} concedes no run on this delivery ({s_overs})."
            if s_overs
            else f"{bw_short} keeps {b_short} to a dot ball."
        )

    if total_runs == 1:
        if pick == 0:
            return f"{b_short} takes 1 run off {bw_short}.{score_tail}"
        if pick == 1:
            return f"Single to {b_short} against {bw_short}.{score_tail}"
        return f"One run added by {b_short} off {bw_short}.{score_tail}"

    if total_runs == 2:
        if pick == 0:
            return f"{b_short} picks up 2 runs off {bw_short}.{score_tail}"
        if pick == 1:
            return f"Two runs scored by {b_short} against {bw_short}.{score_tail}"
        return f"Pair of runs for {b_short} off {bw_short}.{score_tail}"

    return f"{b_short} scores {total_runs} runs off {bw_short}.{score_tail}"
