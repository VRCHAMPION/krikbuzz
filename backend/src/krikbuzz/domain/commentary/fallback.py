"""Contextual, strictly grounded deterministic commentary and priority-event classification.

Design properties:
- Every line derives exclusively from authoritative delivery fields (`build_commentary_input`).
- Never invents shot directions, field placements, speeds, pitch/weather details, crowd
  reactions, emotions, tactical intent, records, or streaks.
- Never credits the bowler on run-outs or the batter on wides/byes/leg-byes.
- Uses `hashlib.blake2b` full-period permutations keyed on `(match_id, cycle, innings, category)`
  for cross-process determinism and zero consecutive repeats — without Python's randomized
  `hash()`, unbounded memory, or extra database queries.
"""

import hashlib
import math
from typing import Any

from krikbuzz.domain.commentary.templates import TEMPLATE_CATEGORIES


def _batter_milestone_crossed(payload: dict[str, Any]) -> str | None:
    """Return 'milestone_50' / 'milestone_100' when authoritative bat runs cross 50 or 100."""
    runs_bat = payload.get("runsOffBat")
    if not isinstance(runs_bat, int) or runs_bat <= 0:
        return None
    crease = payload.get("crease")
    batter = payload.get("batter")
    if not isinstance(crease, dict) or not isinstance(batter, dict):
        return None
    striker = crease.get("striker")
    if not isinstance(striker, dict) or striker.get("name") != batter.get("name"):
        return None
    after = striker.get("runs")
    if not isinstance(after, int):
        return None
    before = after - runs_bat
    if before < 100 <= after:
        return "milestone_100"
    if before < 50 <= after:
        return "milestone_50"
    return None


def priority_reasons(payload: dict[str, Any]) -> tuple[str, ...]:
    """Authoritative priority tags justifying a live LLM commentary request in `priority` mode.

    Note: hat-tricks and partnership milestones require cross-ball history not present in a
    single delivery JSON payload. Every wicket already qualifies as a priority event.
    End-of-over covers maiden overs automatically.
    """
    reasons: list[str] = []
    extras = payload.get("extras") or {}
    extra_type = str(extras.get("type") or "none") if isinstance(extras, dict) else "none"
    extra_runs = int(extras.get("runs") or 0) if isinstance(extras, dict) else 0
    runs_bat = int(payload.get("runsOffBat") or 0)
    unusual_extra = extra_type in ("bye", "leg_bye", "no_ball") or (
        extra_type == "wide" and extra_runs > 1
    )

    if payload.get("wicket") is not None:
        reasons.append("wicket")
    boundary = payload.get("boundary")
    # Only bat boundaries count as `four`/`six` priority events — leg-bye/bye/wide boundaries
    # route to grounded deterministic templates unless accompanied by a wicket/end/result.
    if boundary == 4 and extra_type == "none" and runs_bat == 4:
        reasons.append("four")
    elif boundary == 6 and extra_type == "none" and runs_bat == 6:
        reasons.append("six")
    milestone = _batter_milestone_crossed(payload)
    if milestone is not None:
        reasons.append(milestone)
    if payload.get("inningsEnd") is not None:
        reasons.append("innings_end")
    if payload.get("result") is not None:
        reasons.append("match_result")
    # Prefer deterministic templates for non-wicket/non-terminal unusual extras so LLMs never
    # misattribute leg-byes, byes, wide boundaries, or no-balls to the batter's bat.
    if unusual_extra and not any(r in reasons for r in ("wicket", "innings_end", "match_result")):
        return ()
    is_legal = bool(payload.get("isLegal", True))
    if is_legal and payload.get("legalBallsInOver") == 6:
        reasons.append("end_of_over")
    target = payload.get("target")
    score = payload.get("scoreAfter")
    if isinstance(target, int) and isinstance(score, dict):
        runs = score.get("runs")
        legal_balls = score.get("legalBalls")
        if isinstance(runs, int) and isinstance(legal_balls, int):
            need = target - runs
            rem = 120 - legal_balls
            # Focus closing AI spend on live, competitive chases (skip dead rubbers).
            if need <= 6 or (need <= 18 and rem <= 30) or (rem <= 6 and need <= 18):
                reasons.append("close_chase")
    return tuple(reasons)


def is_priority_delivery(payload: dict[str, Any]) -> bool:
    """True if this delivery qualifies for live LLM commentary in `priority` mode."""
    return bool(priority_reasons(payload))


def _short_name(full: str) -> str:
    parts = full.strip().split()
    return parts[-1] if parts else full


def _stable_uint(seed_text: str) -> int:
    digest = hashlib.blake2b(seed_text.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big")


def select_template_index(
    *,
    category: str,
    count: int,
    seq: int,
    match_id: str = "demo",
    cycle: int = 1,
    innings: int = 1,
) -> int:
    """Deterministically permute `0..count-1` with zero repeats across any `count` deliveries."""
    if count <= 1:
        return 0
    base = _stable_uint(f"{match_id}|{cycle}|{innings}|{category}")
    offset = base % count
    # Pick a coprime stride so (offset + k * step) % count visits every slot before repeating.
    step = (base // count) % (count - 1) + 1
    while math.gcd(step, count) != 1:
        step = (step % (count - 1)) + 1
    cycle_block = max(0, seq) // count
    pos = max(0, seq) % count
    idx = (offset + cycle_block * 7 + pos * step) % count
    # Avoid an accidental wrap-around match when crossing from cycle_block-1 to cycle_block.
    if cycle_block > 0 and pos == 0:
        prev_idx = (offset + (cycle_block - 1) * 7 + (count - 1) * step) % count
        if idx == prev_idx:
            idx = (idx + 1) % count
    return idx


def _select_category(facts: dict[str, Any]) -> str:
    if facts.get("result"):
        return "match_end"
    if facts.get("inningsEnd"):
        return "innings_end"
    wicket = facts.get("wicket")
    if isinstance(wicket, dict):
        return "wicket_run_out" if str(wicket.get("kind") or "") == "run_out" else "wicket_credited"
    extra_type = str(facts.get("extraType") or "none")
    runs_bat = int(facts.get("runsOffBat") or 0)
    # Check extras before boundary so wide/bye/leg-bye 4s never credit the batter
    # and no-ball hits always report the no-ball.
    if extra_type == "wide":
        return "wide"
    if extra_type == "no_ball":
        return "no_ball_bat" if runs_bat > 0 else "no_ball_pure"
    if extra_type == "leg_bye":
        return "leg_bye"
    if extra_type == "bye":
        return "bye"
    boundary = facts.get("boundary")
    if boundary == 6:
        return "six"
    if boundary == 4:
        return "four"
    batter_after = facts.get("batterRunsAfter")
    if isinstance(batter_after, int) and runs_bat > 0:
        before = batter_after - runs_bat
        if before < 100 <= batter_after or before < 50 <= batter_after:
            return "milestone"
    total_runs = int(facts.get("totalRuns") or 0)
    if total_runs == 0:
        return "dot"
    if total_runs == 1:
        return "single"
    if total_runs == 2:
        return "double"
    if total_runs == 3:
        return "triple"
    return "other"


_EXTRA_PREFIXES: dict[str, str] = {
    "wide": "On a wide",
    "no_ball": "On a no-ball",
    "bye": "On a bye",
    "leg_bye": "On a leg-bye",
}


def build_deterministic_commentary(facts: dict[str, Any]) -> str:
    """Produce one concise, natural, strictly factual line from validated delivery facts."""
    seq = int(facts.get("seq") or 0)
    match_id = str(facts.get("matchId") or "demo")
    cycle = int(facts.get("cycle") or 1)
    innings = int(facts.get("innings") or 1)
    batter_full = str(facts.get("batter") or "The batter")
    bowler_full = str(facts.get("bowler") or "The bowler")
    b_short = _short_name(batter_full)
    bw_short = _short_name(bowler_full)
    team = str(facts.get("battingTeam") or "The batting side")
    runs_bat = int(facts.get("runsOffBat") or 0)
    extra_runs = int(facts.get("extraRuns") or 0)
    total_runs = int(facts.get("totalRuns") or 0)
    over_no = int(facts.get("over") or 1)
    label = str(facts.get("label") or f"{over_no}.1")
    score = facts.get("scoreAfter") or {}
    s_runs = score.get("runs")
    s_wkts = score.get("wickets")
    score_str = (
        f"{s_runs}/{s_wkts}" if isinstance(s_runs, int) and isinstance(s_wkts, int) else "0/0"
    )
    wickets_str = str(s_wkts) if isinstance(s_wkts, int) else "0"
    batter_runs = facts.get("batterRunsAfter")
    batter_runs_str = str(batter_runs) if isinstance(batter_runs, int) else "0"

    category = _select_category(facts)
    if category == "other":
        # Non-boundary 4+ runs (e.g., all-run four / overthrow) — never call it a "four"/boundary.
        return f"{b_short} scores {total_runs} runs off {bw_short}. Score moves to {score_str}."

    wicket = facts.get("wicket")
    kind = str(wicket.get("kind") or "out").replace("_", " ") if isinstance(wicket, dict) else ""
    player_out = (
        str(wicket.get("playerOut") or batter_full) if isinstance(wicket, dict) else batter_full
    )
    result_text = str(facts.get("result") or "")

    # Templates referencing {batter_runs} require an authoritative batterRunsAfter value.
    pool = TEMPLATE_CATEGORIES[category]
    if batter_runs is None:
        filtered = tuple(t for t in pool if "{batter_runs}" not in t)
        if filtered:
            pool = filtered

    idx = select_template_index(
        category=category,
        count=len(pool),
        seq=seq,
        match_id=match_id,
        cycle=cycle,
        innings=innings,
    )
    extra_type = str(facts.get("extraType") or "none")
    rendered = pool[idx].format(
        batter=b_short,
        bowler=bw_short,
        team=team,
        score=score_str,
        wickets=wickets_str,
        over=over_no,
        label=label,
        runs=total_runs,
        runs_bat=runs_bat,
        extra_runs=extra_runs,
        run_word="run" if total_runs == 1 else "runs",
        extra_word="run" if extra_runs == 1 else "runs",
        batter_runs=batter_runs_str,
        player_out=player_out,
        kind=kind,
        result=result_text,
        innings=innings,
    )
    if (
        category in ("match_end", "innings_end", "wicket_credited", "wicket_run_out")
        and extra_type in _EXTRA_PREFIXES
    ):
        extra_token = _EXTRA_PREFIXES[extra_type]
        low_rendered = rendered.lower()
        has_extra = (
            ("leg-bye" in low_rendered or "leg bye" in low_rendered)
            if extra_type == "leg_bye"
            else ("no-ball" in low_rendered or "no ball" in low_rendered)
            if extra_type == "no_ball"
            else (extra_type in low_rendered)
        )
        if not has_extra:
            rendered = f"{extra_token}: {rendered}"
    return rendered[:160].rstrip() if len(rendered) > 160 else rendered
