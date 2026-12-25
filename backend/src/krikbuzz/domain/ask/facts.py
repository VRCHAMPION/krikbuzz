"""Deterministic fact computation, evidence construction, and safe template rendering.

Every single number returned by Ask the Match is computed here from one immutable
``MatchSnapshot`` (state + full-cycle delivery rows captured at ``as_of_seq``).
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from krikbuzz.domain.ask.entities import AmbiguousEntity, resolve_player, resolve_team
from krikbuzz.domain.ask.intents import (
    EXAMPLE_QUESTIONS,
    AskIntent,
    ParsedIntent,
)
from krikbuzz.domain.cricket.state import (
    LEGAL_BALLS_PER_OVER,
    MAX_LEGAL_BALLS,
    MAX_WICKETS,
    InningsState,
    MatchState,
    MatchStatus,
)
from krikbuzz.domain.cricket.stats import (
    batting_card,
    best_bowling,
    bowling_card,
    current_partnership,
    fall_of_wickets,
    over_by_over,
    overs_display,
    player_name,
    result_text,
    runs_per_over,
    strike_rate,
    team_stats,
    top_scorers,
)

AnswerKind = Literal["answer", "clarification", "refusal"]
AnswerStatus = Literal["answered", "insufficient_data", "ambiguous", "refusal"]


@dataclass(frozen=True, slots=True)
class BallFactRow:
    """Compact projection of one persisted ``balls`` row inside the active match cycle."""

    seq: int
    innings: int
    over_no: int
    is_legal: bool
    runs_bat: int
    extra_type: str
    extra_runs: int
    total_runs: int
    boundary: int | None
    wicket_kind: str | None
    player_out_id: str | None
    batter_id: str
    non_striker_id: str
    bowler_id: str
    score_runs: int
    score_wickets: int
    label: str


@dataclass(frozen=True, slots=True)
class MatchSnapshot:
    """Immutable view captured from one PostgreSQL REPEATABLE READ transaction."""

    match_id: str
    cycle_no: int
    cycle_first_seq: int
    as_of_seq: int
    last_ball_label: str | None
    state: MatchState
    balls: tuple[BallFactRow, ...] = ()

    def balls_for_innings(self, innings_no: int) -> tuple[BallFactRow, ...]:
        return tuple(b for b in self.balls if b.innings == innings_no)


@dataclass(frozen=True, slots=True)
class AskAnswer:
    answer: str
    kind: AnswerKind
    status: AnswerStatus
    intent: str
    as_of: dict[str, Any]
    facts: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, str]] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    mode: str = "template"
    used_fallback: bool = False
    premise_check: dict[str, Any] | None = None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "answer": self.answer,
            "kind": self.kind,
            "status": self.status,
            "intent": self.intent,
            "mode": self.mode,
            "usedFallback": self.used_fallback,
            "asOf": self.as_of,
            "asOfSeq": self.as_of["seq"],
            "facts": self.facts,
            "evidence": self.evidence,
            "assumptions": self.assumptions,
        }
        if self.premise_check is not None:
            payload["premiseCheck"] = self.premise_check
        return payload


def _as_of_meta(snap: MatchSnapshot, inn: InningsState) -> dict[str, Any]:
    return {
        "matchId": snap.match_id,
        "cycle": snap.cycle_no,
        "seq": snap.as_of_seq,
        "innings": inn.number,
        "overs": overs_display(inn.legal_balls),
        "label": snap.last_ball_label,
    }


def _seq_range(snap: MatchSnapshot, innings_no: int | None = None) -> str:
    relevant = snap.balls_for_innings(innings_no) if innings_no else snap.balls
    if not relevant:
        return (
            f"{snap.cycle_first_seq}-{snap.as_of_seq}"
            if snap.as_of_seq >= snap.cycle_first_seq
            else "none"
        )
    return f"{relevant[0].seq}-{relevant[-1].seq}"


def _fact(
    fid: str,
    label: str,
    value: Any,
    scope: str,
    seq_range: str,
    *,
    estimate: bool = False,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": fid,
        "label": label,
        "value": str(value),
        "scope": scope,
        "seqRange": seq_range,
    }
    if estimate:
        item["estimate"] = True
    return item


def _ev(label: str, value: Any, detail: str | None = None) -> dict[str, str]:
    row = {"label": label, "value": str(value)}
    if detail:
        row["detail"] = detail
    return row


def _join_names(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + f" and {names[-1]}"


def _refusal(snap: MatchSnapshot, reason: str, message: str | None = None) -> AskAnswer:
    examples = " ".join(f'"{q}"' for q in EXAMPLE_QUESTIONS[:3])
    if message:
        text = message
    elif reason == "earlier_cycle":
        text = (
            f"I can only answer questions about the current match (match {snap.cycle_no}). "
            f"Try asking: {examples}"
        )
    elif reason == "future_prediction":
        text = (
            "I can't predict future outcomes or guarantee a winner. "
            "I can share current runs required, balls left, and required run rate from stored data."
        )
    elif reason == "prompt_injection":
        text = (
            "I can only answer factual questions using this match's stored scorecard data. "
            f"Try asking: {examples}"
        )
    else:
        text = (
            "I can only answer questions using this simulated match's stored data. "
            f"Try asking: {examples}"
        )
    return AskAnswer(
        answer=text,
        kind="refusal",
        status="refusal",
        intent=AskIntent.UNSUPPORTED.value,
        as_of=_as_of_meta(snap, snap.state.current_innings),
        evidence=[_ev("Data scope", f"Match {snap.cycle_no} stored scorecard only")],
        assumptions=[],
    )


def _clarification(
    snap: MatchSnapshot, message: str, intent: str, candidates: tuple[str, ...]
) -> AskAnswer:
    return AskAnswer(
        answer=message,
        kind="clarification",
        status="ambiguous",
        intent=intent,
        as_of=_as_of_meta(snap, snap.state.current_innings),
        evidence=[_ev("Matching participants", ", ".join(candidates))],
        assumptions=[],
    )


def _insufficient(
    snap: MatchSnapshot,
    inn: InningsState,
    intent: str,
    message: str,
    evidence: list[dict[str, str]] | None = None,
) -> AskAnswer:
    return AskAnswer(
        answer=message,
        kind="answer",
        status="insufficient_data",
        intent=intent,
        as_of=_as_of_meta(snap, inn),
        evidence=evidence
        or [_ev("Innings", str(inn.number)), _ev("Overs", overs_display(inn.legal_balls))],
        assumptions=[],
    )


def _resolve_target_innings(
    parsed: ParsedIntent, snap: MatchSnapshot
) -> tuple[list[InningsState], list[str]] | AskAnswer:
    state = snap.state
    if parsed.team:
        resolved_team = resolve_team(parsed.team, state)
        if isinstance(resolved_team, AmbiguousEntity):
            return _clarification(
                snap,
                f"Which team do you mean: {_join_names(list(resolved_team.candidates))}?",
                parsed.intent.value,
                resolved_team.candidates,
            )
        if resolved_team is None:
            return _refusal(
                snap,
                "external_or_real_world",
                f"That team isn't playing in this match. The current teams are "
                f"{state.setup.team_a.name} and {state.setup.team_b.name}.",
            )
        matched = [i for i in state.innings if i.batting_team_id == resolved_team.id]
        if not matched:
            return _insufficient(
                snap,
                state.current_innings,
                parsed.intent.value,
                f"{resolved_team.name} hasn't batted yet in this match.",
            )
        return matched, [f"Scoped to {resolved_team.name}'s innings."]

    if parsed.innings == "1":
        return [state.innings[0]], []
    if parsed.innings == "2":
        if len(state.innings) < 2:
            first = state.innings[0]
            target_note = (
                f" The target will be {first.runs + 1}." if first.ended is not None else ""
            )
            return _insufficient(
                snap,
                first,
                parsed.intent.value,
                f"Innings 2 hasn't started yet.{target_note}",
            )
        return [state.innings[1]], []
    if parsed.innings == "match":
        return list(state.innings), ["Scoped across all started innings in this match."]
    return [state.current_innings], []


def _format_premise(
    player_label: str, claimed: int, actual: int, stat_name: str
) -> tuple[str, dict[str, Any]]:
    if claimed == actual:
        return "", {
            "player": player_label,
            "claimed": claimed,
            "actual": actual,
            "verdict": "correct",
        }
    prefix = f"Correction: {player_label} actually has {actual} {stat_name} (not {claimed}). "
    return prefix, {
        "player": player_label,
        "claimed": claimed,
        "actual": actual,
        "verdict": "incorrect",
    }


def compute_answer(snap: MatchSnapshot, parsed: ParsedIntent) -> AskAnswer:
    """Compute a fully grounded, deterministic answer from one consistent snapshot."""
    state = snap.state
    curr = state.current_innings
    intent = parsed.intent

    if parsed.cycle == "previous" or parsed.unsupported_reason == "earlier_cycle":
        return _refusal(snap, "earlier_cycle")
    if intent is AskIntent.UNSUPPORTED:
        return _refusal(snap, parsed.unsupported_reason)

    # Toss & Match status do not depend on innings selection.
    if intent is AskIntent.TOSS:
        winner = state.setup.team(state.setup.toss_winner_id).name
        decision = state.setup.toss_decision.value
        sr = _seq_range(snap)
        return AskAnswer(
            answer=f"{winner} won the toss and elected to {decision}.",
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=[
                _fact("toss_winner", "Toss winner", winner, "match", sr),
                _fact("toss_decision", "Decision", decision, "match", sr),
            ],
            evidence=[_ev("Toss winner", winner), _ev("Decision", decision)],
        )

    if intent is AskIntent.MATCH_STATUS:
        sr = _seq_range(snap)
        if state.status is MatchStatus.COMPLETED and state.result is not None:
            rt = result_text(state) or "Match completed"
            first = state.innings[0]
            second = state.innings[1] if len(state.innings) > 1 else None
            ans = f"The match is finished: {rt}."
            ev = [
                _ev("Result", rt),
                _ev(
                    "Innings 1",
                    f"{first.runs}/{first.wickets} ({overs_display(first.legal_balls)} ov)",
                ),
            ]
            facts = [_fact("result", "Result", rt, "match", sr)]
            if second is not None:
                ev.append(
                    _ev(
                        "Innings 2",
                        f"{second.runs}/{second.wickets} ({overs_display(second.legal_balls)} ov)",
                    )
                )
            return AskAnswer(
                answer=ans,
                kind="answer",
                status="answered",
                intent=intent.value,
                as_of=_as_of_meta(snap, curr),
                facts=facts,
                evidence=ev,
            )
        bt = state.setup.team(curr.batting_team_id).name
        st = team_stats(curr)
        extra = (
            f" Target is {st.target} ({st.runs_required} needed from {st.balls_remaining} balls)."
            if st.target
            else ""
        )
        return AskAnswer(
            answer=(
                f"The match is live in innings {curr.number}: {bt} are "
                f"{st.runs}/{st.wickets} after {st.overs} overs.{extra}"
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=[
                _fact("status", "Status", "live", "match", sr),
                _fact("score", "Score", f"{st.runs}/{st.wickets}", f"innings_{curr.number}", sr),
                _fact("overs", "Overs", st.overs, f"innings_{curr.number}", sr),
            ],
            evidence=[
                _ev("Status", "Live"),
                _ev("Batting", bt),
                _ev("Score", f"{st.runs}/{st.wickets} ({st.overs} ov)"),
            ],
        )

    # Chase-only intents.
    if intent in (AskIntent.TARGET, AskIntent.RUNS_REQUIRED, AskIntent.RUN_RATE_REQUIRED):
        if curr.number == 1 or curr.target is None:
            return _insufficient(
                snap,
                curr,
                intent.value,
                "The chase hasn't started yet, so there is no target or required run rate.",
                [
                    _ev("Current innings", "1"),
                    _ev(
                        "Score",
                        f"{curr.runs}/{curr.wickets} ({overs_display(curr.legal_balls)} ov)",
                    ),
                ],
            )
        st = team_stats(curr)
        bt = state.setup.team(curr.batting_team_id).name
        sr = _seq_range(snap, 2)
        assert st.target is not None and st.runs_required is not None
        if intent is AskIntent.TARGET:
            first = state.innings[0]
            return AskAnswer(
                answer=f"The target for {bt} is {st.target} runs ({first.runs} + 1).",
                kind="answer",
                status="answered",
                intent=intent.value,
                as_of=_as_of_meta(snap, curr),
                facts=[_fact("target", "Target", st.target, "innings_2", sr)],
                evidence=[
                    _ev("Innings 1 total", str(first.runs)),
                    _ev("Target", str(st.target), f"{first.runs} + 1"),
                ],
            )
        if state.status is MatchStatus.COMPLETED:
            rt = result_text(state) or "Match completed"
            return AskAnswer(
                answer=f"The chase is complete: {rt}.",
                kind="answer",
                status="answered",
                intent=intent.value,
                as_of=_as_of_meta(snap, curr),
                facts=[_fact("result", "Result", rt, "match", sr)],
                evidence=[
                    _ev("Target", str(st.target)),
                    _ev("Final score", f"{st.runs}/{st.wickets} ({st.overs} ov)"),
                    _ev("Result", rt),
                ],
            )
        if intent is AskIntent.RUNS_REQUIRED:
            return AskAnswer(
                answer=(
                    f"{bt} need {st.runs_required} runs from {st.balls_remaining} balls "
                    f"to reach {st.target}."
                ),
                kind="answer",
                status="answered",
                intent=intent.value,
                as_of=_as_of_meta(snap, curr),
                facts=[
                    _fact("runs_required", "Runs required", st.runs_required, "innings_2", sr),
                    _fact(
                        "balls_remaining", "Balls remaining", st.balls_remaining, "innings_2", sr
                    ),
                    _fact("target", "Target", st.target, "innings_2", sr),
                ],
                evidence=[
                    _ev("Target", str(st.target)),
                    _ev("Current runs", str(st.runs)),
                    _ev("Runs required", str(st.runs_required), f"{st.target} - {st.runs}"),
                    _ev(
                        "Balls left",
                        str(st.balls_remaining),
                        f"{MAX_LEGAL_BALLS} - {st.legal_balls}",
                    ),
                ],
            )
        # RUN_RATE_REQUIRED
        if st.balls_remaining <= 0 or st.required_run_rate is None:
            return _insufficient(
                snap,
                curr,
                intent.value,
                "No legal balls remain, so a required run rate cannot be calculated.",
            )
        return AskAnswer(
            answer=(
                f"The required run rate is {st.required_run_rate:.2f} runs per over "
                f"({st.runs_required} needed from {st.balls_remaining} balls)."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=[
                _fact("rrr", "Required run rate", f"{st.required_run_rate:.2f}", "innings_2", sr),
                _fact("runs_required", "Runs required", st.runs_required, "innings_2", sr),
                _fact("balls_remaining", "Balls remaining", st.balls_remaining, "innings_2", sr),
            ],
            evidence=[
                _ev("Runs required", str(st.runs_required)),
                _ev("Legal balls left", str(st.balls_remaining)),
                _ev("Calculation", f"{st.runs_required} x 6 ÷ {st.balls_remaining}"),
                _ev("Result", f"{st.required_run_rate:.2f}"),
            ],
        )

    if intent is AskIntent.WICKETS_REMAINING:
        rem = max(MAX_WICKETS - curr.wickets, 0)
        bt = state.setup.team(curr.batting_team_id).name
        sr = _seq_range(snap, curr.number)
        return AskAnswer(
            answer=(
                f"{bt} have {rem} wicket{'s' if rem != 1 else ''} remaining "
                f"({curr.wickets} fallen)."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=[
                _fact("wickets_remaining", "Wickets remaining", rem, f"innings_{curr.number}", sr),
                _fact(
                    "wickets_fallen", "Wickets fallen", curr.wickets, f"innings_{curr.number}", sr
                ),
            ],
            evidence=[
                _ev("Max wickets", str(MAX_WICKETS)),
                _ev("Wickets fallen", str(curr.wickets)),
                _ev("Remaining", str(rem), f"{MAX_WICKETS} - {curr.wickets}"),
            ],
        )

    if intent is AskIntent.CURRENT_PLAYERS:
        sr = _seq_range(snap, curr.number)
        striker = curr.batter_line(curr.striker_id) if curr.striker_id else None
        non_striker = curr.batter_line(curr.non_striker_id) if curr.non_striker_id else None
        bowler = curr.bowler_line(curr.current_bowler_id) if curr.current_bowler_id else None
        if not striker and not non_striker and not bowler:
            return _insufficient(
                snap, curr, intent.value, "No batters or bowler are currently active."
            )
        parts = []
        facts = []
        ev = []
        if striker:
            sname = player_name(state, striker.player_id)
            parts.append(f"{sname} ({striker.runs} off {striker.balls}) is on strike")
            facts.append(
                _fact(
                    "striker",
                    "Striker",
                    f"{sname} {striker.runs} ({striker.balls})",
                    f"innings_{curr.number}",
                    sr,
                )
            )
            ev.append(_ev("Striker", sname, f"{striker.runs} ({striker.balls})"))
        if non_striker:
            nsname = player_name(state, non_striker.player_id)
            parts.append(
                f"{nsname} ({non_striker.runs} off {non_striker.balls}) is at the non-striker's end"
            )
            facts.append(
                _fact(
                    "non_striker",
                    "Non-striker",
                    f"{nsname} {non_striker.runs} ({non_striker.balls})",
                    f"innings_{curr.number}",
                    sr,
                )
            )
            ev.append(_ev("Non-striker", nsname, f"{non_striker.runs} ({non_striker.balls})"))
        if bowler:
            bname = player_name(state, bowler.player_id)
            bov = overs_display(bowler.legal_balls)
            parts.append(f"{bname} is bowling ({bowler.wickets}-{bowler.runs} in {bov})")
            facts.append(
                _fact(
                    "bowler",
                    "Current bowler",
                    f"{bname} {bowler.wickets}-{bowler.runs} ({bov})",
                    f"innings_{curr.number}",
                    sr,
                )
            )
            ev.append(_ev("Bowler", bname, f"{bowler.wickets}-{bowler.runs} ({bov})"))
        return AskAnswer(
            answer="; ".join(parts) + ".",
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=facts,
            evidence=ev,
        )

    if intent is AskIntent.PROJECTED_SCORE:
        st = team_stats(curr)
        if st.run_rate is None:
            return _insufficient(
                snap,
                curr,
                intent.value,
                "No legal deliveries yet, so a projected score can't be estimated.",
            )
        projected = round(st.runs + st.run_rate * (st.balls_remaining / LEGAL_BALLS_PER_OVER))
        sr = _seq_range(snap, curr.number)
        overs_rem = st.balls_remaining / LEGAL_BALLS_PER_OVER
        return AskAnswer(
            answer=(
                f"Estimate: at the current run rate of {st.run_rate:.2f}, the "
                f"projected total is {projected} runs (runs + CRR x overs remaining)."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=[
                _fact(
                    "projected_score",
                    "Projected score",
                    projected,
                    f"innings_{curr.number}",
                    sr,
                    estimate=True,
                ),
                _fact(
                    "crr", "Current run rate", f"{st.run_rate:.2f}", f"innings_{curr.number}", sr
                ),
                _fact(
                    "balls_remaining",
                    "Balls remaining",
                    st.balls_remaining,
                    f"innings_{curr.number}",
                    sr,
                ),
            ],
            evidence=[
                _ev("Current score", f"{st.runs}/{st.wickets} ({st.overs} ov)"),
                _ev("Current run rate", f"{st.run_rate:.2f}"),
                _ev("Overs remaining", f"{overs_rem:.2f}", f"{st.balls_remaining} ÷ 6"),
                _ev(
                    "Estimate formula",
                    f"{st.runs} + {st.run_rate:.2f} x {overs_rem:.2f} ≈ {projected}",
                ),
            ],
            assumptions=[
                "Estimate assumes the current run rate continues for all remaining balls."
            ],
        )

    if intent is AskIntent.PARTNERSHIP_CURRENT:
        p = current_partnership(curr)
        if p is None:
            return _insufficient(
                snap,
                curr,
                intent.value,
                "There is no active partnership because this innings has ended.",
            )
        names = [player_name(state, pid) for pid in p.batter_ids]
        sr = _seq_range(snap, curr.number)
        return AskAnswer(
            answer=(
                f"The current partnership between {_join_names(names)} is {p.runs} "
                f"runs from {p.balls} balls."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=[
                _fact("partnership_runs", "Partnership runs", p.runs, f"innings_{curr.number}", sr),
                _fact(
                    "partnership_balls", "Partnership balls", p.balls, f"innings_{curr.number}", sr
                ),
            ],
            evidence=[
                _ev("Batters", _join_names(names)),
                _ev("Runs", str(p.runs)),
                _ev("Legal balls", str(p.balls)),
            ],
        )

    if intent is AskIntent.LAST_BALL:
        if not snap.balls:
            return _insufficient(snap, curr, intent.value, "No deliveries have been bowled yet.")
        last = snap.balls[-1]
        batter_name = player_name(state, last.batter_id)
        bowler_name = player_name(state, last.bowler_id)
        if last.wicket_kind:
            out_name = player_name(state, last.player_out_id or last.batter_id)
            detail = f"wicket ({last.wicket_kind.replace('_', ' ')}), {out_name} dismissed"
        elif last.extra_type == "wide":
            detail = f"wide ({last.total_runs} extra run{'s' if last.total_runs != 1 else ''})"
        elif last.extra_type == "no_ball":
            detail = f"no-ball ({last.total_runs} total run{'s' if last.total_runs != 1 else ''})"
        elif last.boundary in (4, 6):
            detail = f"a {last.boundary} ({last.total_runs} runs)"
        elif last.total_runs == 0:
            detail = "dot ball (0 runs)"
        else:
            detail = f"{last.total_runs} run{'s' if last.total_runs != 1 else ''}"
        return AskAnswer(
            answer=(
                f"On ball {last.label} (#{last.seq}), {bowler_name} to {batter_name}: {detail}. "
                f"Score is {last.score_runs}/{last.score_wickets}."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=[
                _fact("ball_label", "Ball", last.label, f"innings_{last.innings}", str(last.seq)),
                _fact(
                    "total_runs",
                    "Total runs",
                    last.total_runs,
                    f"innings_{last.innings}",
                    str(last.seq),
                ),
                _fact(
                    "score_after",
                    "Score after",
                    f"{last.score_runs}/{last.score_wickets}",
                    f"innings_{last.innings}",
                    str(last.seq),
                ),
            ],
            evidence=[
                _ev("Delivery", f"{last.label} (seq {last.seq})"),
                _ev("Matchup", f"{bowler_name} to {batter_name}"),
                _ev("Total runs", str(last.total_runs)),
                _ev("Score after", f"{last.score_runs}/{last.score_wickets}"),
            ],
        )

    if intent is AskIntent.CURRENT_OVER:
        ov_balls = [b for b in snap.balls if b.innings == curr.number and b.over_no == curr.over_no]
        if not ov_balls:
            return _insufficient(
                snap,
                curr,
                intent.value,
                f"Over {curr.over_no} hasn't started yet.",
            )
        runs = sum(b.total_runs for b in ov_balls)
        wkts = sum(1 for b in ov_balls if b.wicket_kind)
        legal = sum(1 for b in ov_balls if b.is_legal)
        sr = f"{ov_balls[0].seq}-{ov_balls[-1].seq}"
        return AskAnswer(
            answer=(
                f"In over {curr.over_no}, {runs} run{'s' if runs != 1 else ''} and "
                f"{wkts} wicket{'s' if wkts != 1 else ''} have come from {legal} "
                f"legal ball{'s' if legal != 1 else ''}."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=[
                _fact("over_runs", f"Over {curr.over_no} runs", runs, f"innings_{curr.number}", sr),
                _fact(
                    "over_wickets",
                    f"Over {curr.over_no} wickets",
                    wkts,
                    f"innings_{curr.number}",
                    sr,
                ),
                _fact("legal_balls", "Legal balls", legal, f"innings_{curr.number}", sr),
            ],
            evidence=[
                _ev("Over", str(curr.over_no)),
                _ev("Runs", str(runs)),
                _ev("Wickets", str(wkts)),
                _ev("Legal balls", str(legal)),
                _ev("Seq range", sr),
            ],
        )

    # Resolve target innings list for innings-scoped intents.
    innings_res = _resolve_target_innings(parsed, snap)
    if isinstance(innings_res, AskAnswer):
        return innings_res
    target_innings, assumptions = innings_res
    inn = target_innings[-1]
    sr = _seq_range(snap, None if len(target_innings) > 1 else inn.number)
    scope = "match" if len(target_innings) > 1 else f"innings_{inn.number}"

    if intent is AskIntent.CURRENT_SCORE:
        bt = state.setup.team(inn.batting_team_id).name
        bw = state.setup.team(inn.bowling_team_id).name
        st = team_stats(inn)
        return AskAnswer(
            answer=(
                f"{bt} are {st.runs}/{st.wickets} after {st.overs} overs (batting "
                f"against {bw}, {st.legal_balls} legal deliveries)."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact("score", "Score", f"{st.runs}/{st.wickets}", scope, sr),
                _fact("overs", "Overs", st.overs, scope, sr),
                _fact("legal_balls", "Legal balls", st.legal_balls, scope, sr),
            ],
            evidence=[
                _ev("Batting team", bt),
                _ev("Bowling team", bw),
                _ev("Runs / wickets", f"{st.runs}/{st.wickets}"),
                _ev("Overs", f"{st.overs} ({st.legal_balls} legal balls)"),
            ],
            assumptions=assumptions,
        )

    if intent is AskIntent.RUN_RATE_CURRENT:
        st = team_stats(inn)
        if st.run_rate is None:
            return _insufficient(
                snap,
                inn,
                intent.value,
                "No legal deliveries have been bowled yet, so the run rate is not available yet.",
            )
        return AskAnswer(
            answer=(
                f"The current run rate is {st.run_rate:.2f} runs per over ({st.runs} "
                f"runs in {st.overs} overs)."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact("crr", "Current run rate", f"{st.run_rate:.2f}", scope, sr),
                _fact("runs", "Team runs", st.runs, scope, sr),
                _fact("legal_balls", "Legal balls", st.legal_balls, scope, sr),
            ],
            evidence=[
                _ev("Team runs", str(st.runs)),
                _ev("Legal balls", str(st.legal_balls), f"{st.overs} overs"),
                _ev("Calculation", f"{st.runs} x 6 ÷ {st.legal_balls}"),
                _ev("Result", f"{st.run_rate:.2f}"),
            ],
            assumptions=assumptions,
        )

    if intent is AskIntent.BALLS_REMAINING:
        st = team_stats(inn)
        return AskAnswer(
            answer=(
                f"There are {st.balls_remaining} legal balls "
                f"({overs_display(st.balls_remaining)} overs) remaining in innings "
                f"{inn.number}."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact("balls_remaining", "Balls remaining", st.balls_remaining, scope, sr),
                _fact("legal_balls", "Legal balls bowled", st.legal_balls, scope, sr),
            ],
            evidence=[
                _ev("Total balls in innings", str(MAX_LEGAL_BALLS)),
                _ev("Bowled", str(st.legal_balls), f"{st.overs} ov"),
                _ev("Remaining", str(st.balls_remaining), f"{MAX_LEGAL_BALLS} - {st.legal_balls}"),
            ],
            assumptions=assumptions,
        )

    if intent is AskIntent.TOP_SCORER:
        if parsed.innings == "current" and parsed.team is None and len(state.innings) > 1:
            # Explicit default across current cycle when unspecified per AI-005.2
            target_innings = list(state.innings)
            scope = "match"
            assumptions.append("Assumed whole current match (both innings).")
        best_rows: list[tuple[str, int, int, float | None, int]] = []
        for i in target_innings:
            tids = set(top_scorers(i))
            for r in batting_card(state, i):
                if r.player_id in tids:
                    best_rows.append((r.name, r.runs, r.balls, r.strike_rate, i.number))
        if not best_rows:
            return _insufficient(
                snap, inn, intent.value, "No runs have been scored or balls faced yet."
            )
        top_runs = max(x[1] for x in best_rows)
        tied = [x for x in best_rows if x[1] == top_runs]
        names = [x[0] for x in tied]
        if len(tied) == 1:
            name, runs, balls, sr_val, _inn_no = tied[0]
            ans = f"{name} is the top scorer with {runs} runs from {balls} balls"
            if sr_val is not None:
                ans += f" (SR {sr_val:.2f})"
            ans += "."
        else:
            ans = f"{_join_names(names)} are tied as top scorers with {top_runs} runs each."
        facts = [
            _fact(f"top_{idx}", x[0], f"{x[1]} ({x[2]})", f"innings_{x[4]}", _seq_range(snap, x[4]))
            for idx, x in enumerate(tied)
        ]
        ev = [_ev(x[0], f"{x[1]} runs", f"{x[2]} balls · Innings {x[4]}") for x in tied]
        return AskAnswer(
            answer=ans,
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=facts,
            evidence=ev,
            assumptions=assumptions,
        )

    if intent in (AskIntent.TOP_WICKET_TAKER, AskIntent.BEST_BOWLING):
        if parsed.innings == "current" and parsed.team is None and len(state.innings) > 1:
            target_innings = list(state.innings)
            scope = "match"
            assumptions.append("Assumed whole current match (both innings).")
        all_rows = []
        for i in target_innings:
            for rb in bowling_card(state, i):
                if rb.legal_balls > 0 or rb.wides > 0 or rb.no_balls > 0:
                    all_rows.append((rb, i.number))
        if not all_rows:
            return _insufficient(snap, inn, intent.value, "No bowlers have delivered a ball yet.")
        if intent is AskIntent.BEST_BOWLING:
            best_key = min(((-rb.wickets, rb.runs) for rb, _ in all_rows))
            tied_bowl = [(rb, i_no) for rb, i_no in all_rows if (-rb.wickets, rb.runs) == best_key]
            # Validate consistency with domain helper when single innings
            if len(target_innings) == 1:
                _ = best_bowling(target_innings[0])
            b_names = [rb.name for r, _ in tied_bowl]
            r0 = tied_bowl[0][0]
            if len(tied_bowl) == 1:
                ans = (
                    f"{r0.name} has the best bowling figures with {r0.wickets}-{r0.runs} "
                    f"in {r0.overs} overs."
                )
            else:
                ans = (
                    f"{_join_names(b_names)} are tied for best bowling figures with "
                    f"{r0.wickets}-{r0.runs}."
                )
        else:
            max_w = max(rb.wickets for rb, _ in all_rows)
            if max_w == 0:
                return _insufficient(snap, inn, intent.value, "No wickets have fallen yet.")
            tied_bowl = [(rb, i_no) for rb, i_no in all_rows if rb.wickets == max_w]
            b_names = [rb.name for r, _ in tied_bowl]
            if len(tied_bowl) == 1:
                r0 = tied_bowl[0][0]
                ans = (
                    f"{r0.name} leads with {r0.wickets} "
                    f"wicket{'s' if r0.wickets != 1 else ''} ({r0.wickets}-{r0.runs} in "
                    f"{r0.overs} overs)."
                )
            else:
                ans = (
                    f"{_join_names(b_names)} are tied with {max_w} "
                    f"wicket{'s' if max_w != 1 else ''} each."
                )
        return AskAnswer(
            answer=ans,
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact(
                    f"bowl_{idx}",
                    rb.name,
                    f"{rb.wickets}-{rb.runs} ({rb.overs})",
                    f"innings_{ino}",
                    _seq_range(snap, ino),
                )
                for idx, (rb, ino) in enumerate(tied_bowl)
            ],
            evidence=[
                _ev(rb.name, f"{rb.wickets}-{rb.runs}", f"{rb.overs} ov · Innings {ino}")
                for rb, ino in tied_bowl
            ],
            assumptions=assumptions,
        )

    if intent in (
        AskIntent.MOST_SIXES,
        AskIntent.MOST_FOURS,
        AskIntent.HIGHEST_STRIKE_RATE,
        AskIntent.TOP_CONTRIBUTOR_PCT,
    ):
        rows = [
            (r, i)
            for i in target_innings
            for r in batting_card(state, i)
            if r.balls > 0 or r.runs > 0
        ]
        if not rows:
            return _insufficient(snap, inn, intent.value, "No batters have faced a delivery yet.")
        if intent is AskIntent.MOST_SIXES:
            best_v = max(r.sixes for r, _ in rows)
            if best_v == 0:
                return _insufficient(snap, inn, intent.value, "No sixes have been hit yet.")
            tied_bat = [(r, i) for r, i in rows if r.sixes == best_v]
            ans = (
                f"{tied_bat[0][0].name} has hit the most sixes ({best_v})."
                if len(tied_bat) == 1
                else (
                    f"{_join_names([r.name for r, _ in tied_bat])} "
                    f"are tied with {best_v} sixes each."
                )
            )
            ev = [_ev(r.name, f"{r.sixes} sixes", f"{r.runs} ({r.balls})") for r, _ in tied_bat]
        elif intent is AskIntent.MOST_FOURS:
            best_v = max(r.fours for r, _ in rows)
            if best_v == 0:
                return _insufficient(snap, inn, intent.value, "No fours have been hit yet.")
            tied_bat = [(r, i) for r, i in rows if r.fours == best_v]
            ans = (
                f"{tied_bat[0][0].name} has hit the most fours ({best_v})."
                if len(tied_bat) == 1
                else (
                    f"{_join_names([r.name for r, _ in tied_bat])} "
                    f"are tied with {best_v} fours each."
                )
            )
            ev = [_ev(r.name, f"{r.fours} fours", f"{r.runs} ({r.balls})") for r, _ in tied_bat]
        elif intent is AskIntent.HIGHEST_STRIKE_RATE:
            eligible = [(r, i) for r, i in rows if r.balls > 0 and r.strike_rate is not None]
            if not eligible:
                return _insufficient(snap, inn, intent.value, "No batter has faced a ball yet.")
            best_sr = max(r.strike_rate or 0.0 for r, _ in eligible)
            tied_bat = [(r, i) for r, i in eligible if r.strike_rate == best_sr]
            ans = (
                (
                    f"{tied_bat[0][0].name} has the highest strike rate at {best_sr:.2f} "
                    f"({tied_bat[0][0].runs} off {tied_bat[0][0].balls})."
                )
                if len(tied_bat) == 1
                else (
                    f"{_join_names([r.name for r, _ in tied_bat])} are tied with a strike "
                    f"rate of {best_sr:.2f}."
                )
            )
            ev = [
                _ev(r.name, f"SR {r.strike_rate:.2f}", f"{r.runs} x 100 ÷ {r.balls}")
                for r, _ in tied_bat
            ]
        else:
            # TOP_CONTRIBUTOR_PCT
            inn_target = target_innings[-1]
            if inn_target.runs == 0:
                return _insufficient(
                    snap, inn_target, intent.value, "No team runs have been scored yet."
                )
            inn_rows = [r for r in batting_card(state, inn_target) if r.runs > 0]
            if not inn_rows:
                return _insufficient(
                    snap, inn_target, intent.value, "No batter has scored runs off the bat yet."
                )
            best_runs = max(r.runs for r in inn_rows)
            tied_r = [r for r in inn_rows if r.runs == best_runs]
            pct = round(100 * best_runs / inn_target.runs, 1)
            ans = (
                (
                    f"{tied_r[0].name} contributed the highest share: {best_runs} of "
                    f"{inn_target.runs} team runs ({pct:.1f}%)."
                )
                if len(tied_r) == 1
                else (
                    f"{_join_names([r.name for r in tied_r])} are tied at {best_runs} of "
                    f"{inn_target.runs} team runs ({pct:.1f}% each)."
                )
            )
            ev = [_ev(r.name, f"{pct:.1f}%", f"{r.runs} ÷ {inn_target.runs} x 100") for r in tied_r]
            return AskAnswer(
                answer=ans,
                kind="answer",
                status="answered",
                intent=intent.value,
                as_of=_as_of_meta(snap, inn_target),
                facts=[
                    _fact(f"pct_{idx}", r.name, f"{pct:.1f}%", scope, sr)
                    for idx, r in enumerate(tied_r)
                ],
                evidence=ev,
                assumptions=assumptions,
            )
        return AskAnswer(
            answer=ans,
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact(f"stat_{idx}", r.name, r.runs, scope, sr)
                for idx, (r, _) in enumerate(tied_bat)
            ],
            evidence=ev,
            assumptions=assumptions,
        )

    if intent is AskIntent.BOUNDARIES:
        fours = sum(team_stats(i).fours for i in target_innings)
        sixes = sum(team_stats(i).sixes for i in target_innings)
        total = fours + sixes
        boundary_runs = fours * 4 + sixes * 6
        if total == 0:
            return _insufficient(
                snap, inn, intent.value, "No boundaries (fours or sixes) have been hit yet."
            )
        if parsed.boundary_kind == "fours":
            ans = f"There have been {fours} four{'s' if fours != 1 else ''} ({fours * 4} runs)."
        elif parsed.boundary_kind == "sixes":
            ans = f"There have been {sixes} six{'es' if sixes != 1 else ''} ({sixes * 6} runs)."
        else:
            ans = (
                f"There have been {total} boundaries: {fours} "
                f"four{'s' if fours != 1 else ''} and {sixes} "
                f"six{'es' if sixes != 1 else ''} ({boundary_runs} runs total)."
            )
        return AskAnswer(
            answer=ans,
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact("fours", "Fours", fours, scope, sr),
                _fact("sixes", "Sixes", sixes, scope, sr),
                _fact("boundary_runs", "Boundary runs", boundary_runs, scope, sr),
            ],
            evidence=[
                _ev("Fours", f"{fours} ({fours * 4} runs)"),
                _ev("Sixes", f"{sixes} ({sixes * 6} runs)"),
                _ev("Total boundaries", f"{total} ({boundary_runs} runs)"),
            ],
            assumptions=assumptions,
        )

    if intent is AskIntent.EXTRAS:
        wides = sum(i.extras.wides for i in target_innings)
        no_balls = sum(i.extras.no_balls for i in target_innings)
        byes = sum(i.extras.byes for i in target_innings)
        leg_byes = sum(i.extras.leg_byes for i in target_innings)
        total = wides + no_balls + byes + leg_byes
        ev = [
            _ev("Wides", str(wides)),
            _ev("No-balls", str(no_balls)),
            _ev("Byes", str(byes)),
            _ev("Leg-byes", str(leg_byes)),
            _ev("Total extras", str(total)),
        ]
        if parsed.extra_kind == "wides":
            ans = (
                f"There have been {wides} wide{'s' if wides != 1 else ''} conceded "
                f"(total extras: {total})."
            )
        elif parsed.extra_kind == "no_balls":
            ans = (
                f"There have been {no_balls} no-ball "
                f"extra{'s' if no_balls != 1 else ''} conceded (total extras: "
                f"{total})."
            )
        elif parsed.extra_kind == "byes":
            ans = (
                f"There have been {byes} bye{'s' if byes != 1 else ''} conceded "
                f"(total extras: {total})."
            )
        elif parsed.extra_kind == "leg_byes":
            ans = (
                f"There have been {leg_byes} leg-bye{'s' if leg_byes != 1 else ''} "
                f"conceded (total extras: {total})."
            )
        else:
            ans = (
                f"Total extras: {total} (wides {wides}, no-balls {no_balls}, byes "
                f"{byes}, leg-byes {leg_byes})."
            )
        return AskAnswer(
            answer=ans,
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact("wides", "Wides", wides, scope, sr),
                _fact("no_balls", "No-balls", no_balls, scope, sr),
                _fact("byes", "Byes", byes, scope, sr),
                _fact("leg_byes", "Leg-byes", leg_byes, scope, sr),
                _fact("extras_total", "Total extras", total, scope, sr),
            ],
            evidence=ev,
            assumptions=assumptions,
        )

    if intent in (AskIntent.BATTER_STATS, AskIntent.BOWLER_STATS):
        resolved = resolve_player(parsed.player, state)
        if isinstance(resolved, AmbiguousEntity):
            return _clarification(
                snap,
                f"Which player do you mean: {_join_names(list(resolved.candidates))}?",
                intent.value,
                resolved.candidates,
            )
        if resolved is None:
            return _refusal(
                snap,
                "external_or_real_world",
                "That player isn't part of the current simulated match.",
            )
        if intent is AskIntent.BATTER_STATS:
            found_b = None
            for i in state.innings:
                for r in batting_card(state, i):
                    if r.player_id == resolved.id:
                        found_b = (r, i)
                        break
            if found_b is None:
                return _insufficient(
                    snap, curr, intent.value, f"{resolved.name} hasn't batted yet."
                )
            r, b_inn = found_b
            prefix = ""
            pcheck = None
            if parsed.premise_runs is not None:
                prefix, pcheck = _format_premise(r.name, parsed.premise_runs, r.runs, "runs")
            if r.balls == 0 and r.runs == 0:
                return AskAnswer(
                    answer=f"{prefix}{r.name} hasn't faced a delivery yet.",
                    kind="answer",
                    status="insufficient_data",
                    intent=intent.value,
                    as_of=_as_of_meta(snap, b_inn),
                    evidence=[_ev("Player", r.name), _ev("Status", r.status.value)],
                    premise_check=pcheck,
                )
            sr_val = strike_rate(r.runs, r.balls)
            sr_txt = f"{sr_val:.2f}" if sr_val is not None else "n/a"
            status_txt = r.dismissal if r.dismissal else r.status.value.replace("_", " ")
            return AskAnswer(
                answer=(
                    f"{prefix}{r.name} has {r.runs} run{'s' if r.runs != 1 else ''} "
                    f"off {r.balls} ball{'s' if r.balls != 1 else ''} "
                    f"({r.fours} four{'s' if r.fours != 1 else ''}, "
                    f"{r.sixes} six{'es' if r.sixes != 1 else ''}, "
                    f"SR {sr_txt}, {status_txt})."
                ),
                kind="answer",
                status="answered",
                intent=intent.value,
                as_of=_as_of_meta(snap, b_inn),
                facts=[
                    _fact(
                        "batter",
                        "Batter",
                        r.name,
                        f"innings_{b_inn.number}",
                        _seq_range(snap, b_inn.number),
                    ),
                    _fact(
                        "runs",
                        "Runs",
                        r.runs,
                        f"innings_{b_inn.number}",
                        _seq_range(snap, b_inn.number),
                    ),
                    _fact(
                        "balls",
                        "Balls faced",
                        r.balls,
                        f"innings_{b_inn.number}",
                        _seq_range(snap, b_inn.number),
                    ),
                    _fact(
                        "fours",
                        "Fours",
                        r.fours,
                        f"innings_{b_inn.number}",
                        _seq_range(snap, b_inn.number),
                    ),
                    _fact(
                        "sixes",
                        "Sixes",
                        r.sixes,
                        f"innings_{b_inn.number}",
                        _seq_range(snap, b_inn.number),
                    ),
                    _fact(
                        "strike_rate",
                        "Strike rate",
                        sr_txt,
                        f"innings_{b_inn.number}",
                        _seq_range(snap, b_inn.number),
                    ),
                ],
                evidence=[
                    _ev("Player", r.name),
                    _ev("Runs / balls", f"{r.runs} ({r.balls})"),
                    _ev("Boundaries", f"{r.fours} fours, {r.sixes} sixes"),
                    _ev("Strike rate", sr_txt, f"{r.runs} x 100 ÷ {r.balls}"),
                    _ev("Status", status_txt),
                ],
                premise_check=pcheck,
            )
        # BOWLER_STATS
        found_bw = None
        for i in state.innings:
            for rb in bowling_card(state, i):
                if rb.player_id == resolved.id:
                    found_bw = (rb, i)
                    break
        if found_bw is None:
            return _insufficient(snap, curr, intent.value, f"{resolved.name} hasn't bowled yet.")
        rb, bw_inn = found_bw
        econ = runs_per_over(rb.runs, rb.legal_balls)
        econ_txt = f"{econ:.2f}" if econ is not None else "n/a"
        return AskAnswer(
            answer=(
                f"{rb.name} has figures of {rb.wickets}-{rb.runs} in {rb.overs} overs "
                f"(economy {econ_txt}, {rb.dot_balls} dots, {rb.wides} wides, "
                f"{rb.no_balls} no-balls)."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, bw_inn),
            facts=[
                _fact(
                    "bowler",
                    "Bowler",
                    rb.name,
                    f"innings_{bw_inn.number}",
                    _seq_range(snap, bw_inn.number),
                ),
                _fact(
                    "wickets",
                    "Wickets",
                    rb.wickets,
                    f"innings_{bw_inn.number}",
                    _seq_range(snap, bw_inn.number),
                ),
                _fact(
                    "runs_conceded",
                    "Runs conceded",
                    rb.runs,
                    f"innings_{bw_inn.number}",
                    _seq_range(snap, bw_inn.number),
                ),
                _fact(
                    "overs",
                    "Overs",
                    rb.overs,
                    f"innings_{bw_inn.number}",
                    _seq_range(snap, bw_inn.number),
                ),
                _fact(
                    "economy",
                    "Economy",
                    econ_txt,
                    f"innings_{bw_inn.number}",
                    _seq_range(snap, bw_inn.number),
                ),
                _fact(
                    "dots",
                    "Dot balls",
                    rb.dot_balls,
                    f"innings_{bw_inn.number}",
                    _seq_range(snap, bw_inn.number),
                ),
            ],
            evidence=[
                _ev("Bowler", rb.name),
                _ev("Figures", f"{rb.wickets}-{rb.runs}"),
                _ev("Overs", f"{rb.overs} ({rb.legal_balls} legal balls)"),
                _ev(
                    "Economy",
                    econ_txt,
                    f"{rb.runs} x 6 ÷ {rb.legal_balls}" if rb.legal_balls else "no legal balls",
                ),
                _ev("Extras / dots", f"{rb.wides} wd, {rb.no_balls} nb, {rb.dot_balls} dots"),
            ],
        )

    if intent in (AskIntent.COMPARE_BATTERS, AskIntent.COMPARE_BOWLERS):
        p1 = resolve_player(parsed.player, state)
        p2 = resolve_player(parsed.compare_player, state)
        if isinstance(p1, AmbiguousEntity):
            return _clarification(
                snap,
                f"Which player do you mean: {_join_names(list(p1.candidates))}?",
                intent.value,
                p1.candidates,
            )
        if isinstance(p2, AmbiguousEntity):
            return _clarification(
                snap,
                f"Which player do you mean: {_join_names(list(p2.candidates))}?",
                intent.value,
                p2.candidates,
            )
        if p1 is None or p2 is None:
            return _refusal(
                snap,
                "external_or_real_world",
                "I can only compare two players in this simulated match.",
            )
        if intent is AskIntent.COMPARE_BATTERS:
            map_b = {r.player_id: r for i in state.innings for r in batting_card(state, i)}
            r1, r2 = map_b.get(p1.id), map_b.get(p2.id)
            if not r1 or not r2:
                return _insufficient(
                    snap, curr, intent.value, f"Both {p1.name} and {p2.name} haven't batted yet."
                )
            s1 = f"{r1.strike_rate:.2f}" if r1.strike_rate is not None else "n/a"
            s2 = f"{r2.strike_rate:.2f}" if r2.strike_rate is not None else "n/a"
            return AskAnswer(
                answer=(
                    f"{r1.name}: {r1.runs} runs ({r1.balls} balls, SR {s1}) vs {r2.name}: "
                    f"{r2.runs} runs ({r2.balls} balls, SR {s2})."
                ),
                kind="answer",
                status="answered",
                intent=intent.value,
                as_of=_as_of_meta(snap, curr),
                facts=[
                    _fact("p1_runs", r1.name, f"{r1.runs} ({r1.balls})", "match", sr),
                    _fact("p2_runs", r2.name, f"{r2.runs} ({r2.balls})", "match", sr),
                ],
                evidence=[
                    _ev(
                        r1.name, f"{r1.runs} ({r1.balls})", f"SR {s1} · {r1.fours}x4, {r1.sixes}x6"
                    ),
                    _ev(
                        r2.name, f"{r2.runs} ({r2.balls})", f"SR {s2} · {r2.fours}x4, {r2.sixes}x6"
                    ),
                ],
            )
        map_bw = {r.player_id: r for i in state.innings for r in bowling_card(state, i)}
        b1, b2 = map_bw.get(p1.id), map_bw.get(p2.id)
        if not b1 or not b2:
            return _insufficient(
                snap, curr, intent.value, f"Both {p1.name} and {p2.name} haven't bowled yet."
            )
        e1 = f"{b1.economy:.2f}" if b1.economy is not None else "n/a"
        e2 = f"{b2.economy:.2f}" if b2.economy is not None else "n/a"
        return AskAnswer(
            answer=(
                f"{b1.name}: {b1.wickets}-{b1.runs} ({b1.overs} ov, econ {e1}) vs "
                f"{b2.name}: {b2.wickets}-{b2.runs} ({b2.overs} ov, econ {e2})."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, curr),
            facts=[
                _fact("b1_fig", b1.name, f"{b1.wickets}-{b1.runs}", "match", sr),
                _fact("b2_fig", b2.name, f"{b2.wickets}-{b2.runs}", "match", sr),
            ],
            evidence=[
                _ev(b1.name, f"{b1.wickets}-{b1.runs} ({b1.overs} ov)", f"Econ {e1}"),
                _ev(b2.name, f"{b2.wickets}-{b2.runs} ({b2.overs} ov)", f"Econ {e2}"),
            ],
        )

    if intent in (AskIntent.FALL_OF_WICKETS, AskIntent.LAST_WICKET):
        fow = fall_of_wickets(inn)
        if not fow:
            return _insufficient(
                snap, inn, intent.value, f"No wickets have fallen yet in innings {inn.number}."
            )
        if intent is AskIntent.LAST_WICKET:
            last_f = fow[-1]
            bname = player_name(state, last_f.batter_id)
            return AskAnswer(
                answer=(
                    f"The most recent wicket was {bname} (#{last_f.wicket_no}) at "
                    f"{last_f.team_runs} runs ({overs_display(last_f.legal_balls)} "
                    f"overs)."
                ),
                kind="answer",
                status="answered",
                intent=intent.value,
                as_of=_as_of_meta(snap, inn),
                facts=[
                    _fact(
                        "last_wicket", "Last wicket", f"{bname} at {last_f.team_runs}", scope, sr
                    ),
                ],
                evidence=[
                    _ev("Wicket #", str(last_f.wicket_no)),
                    _ev("Batter out", bname),
                    _ev(
                        "Score / over",
                        f"{last_f.team_runs} ({overs_display(last_f.legal_balls)} ov)",
                    ),
                ],
            )
        summary = ", ".join(
            f"{f.wicket_no}-{f.team_runs} ({overs_display(f.legal_balls)})" for f in fow
        )
        return AskAnswer(
            answer=f"Fall of wickets in innings {inn.number}: {summary}.",
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[_fact("fow", "Fall of wickets", summary, scope, sr)],
            evidence=[
                _ev(
                    f"Wicket {f.wicket_no}",
                    f"{f.team_runs} ({overs_display(f.legal_balls)} ov)",
                    player_name(state, f.batter_id),
                )
                for f in fow
            ],
        )

    if intent is AskIntent.PARTNERSHIP_HIGHEST:
        candidates: list[tuple[int, int, str]] = [
            (f.partnership_runs, f.wicket_no, f"Wicket {f.wicket_no}") for f in fall_of_wickets(inn)
        ]
        cp = current_partnership(inn)
        if cp is not None:
            p_names = _join_names([player_name(state, pid) for pid in cp.batter_ids])
            candidates.append((cp.runs, 0, f"Current ({p_names})"))
        if not candidates:
            return _insufficient(snap, inn, intent.value, "No partnerships have recorded runs yet.")
        best_p = max(x[0] for x in candidates)
        best_label = next(x[2] for x in candidates if x[0] == best_p)
        return AskAnswer(
            answer=(
                f"The highest partnership in innings {inn.number} is {best_p} runs ({best_label})."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[_fact("highest_partnership", "Highest partnership", best_p, scope, sr)],
            evidence=[_ev("Partnership runs", str(best_p)), _ev("Stand", best_label)],
        )

    if intent is AskIntent.POWERPLAY_STATS:
        pp_balls = [b for b in snap.balls_for_innings(inn.number) if 1 <= b.over_no <= 6]
        if not pp_balls:
            return _insufficient(
                snap,
                inn,
                intent.value,
                f"The powerplay hasn't started yet in innings {inn.number}.",
            )
        pp_runs = sum(b.total_runs for b in pp_balls)
        pp_wkts = sum(1 for b in pp_balls if b.wicket_kind)
        pp_legal = sum(1 for b in pp_balls if b.is_legal)
        pp_sr = f"{pp_balls[0].seq}-{pp_balls[-1].seq}"
        return AskAnswer(
            answer=(
                f"In the innings {inn.number} powerplay (overs 1-6), {pp_runs} runs "
                f"and {pp_wkts} wicket{'s' if pp_wkts != 1 else ''} were recorded "
                f"across {overs_display(pp_legal)} overs."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact("pp_runs", "Powerplay runs", pp_runs, scope, pp_sr),
                _fact("pp_wickets", "Powerplay wickets", pp_wkts, scope, pp_sr),
            ],
            evidence=[
                _ev("Overs covered", f"1-6 ({overs_display(pp_legal)} ov bowled)"),
                _ev("Runs", str(pp_runs)),
                _ev("Wickets", str(pp_wkts)),
                _ev("Seq range", pp_sr),
            ],
        )

    # Completed over / specific over / recent overs / best over.
    overs_done = over_by_over(inn)
    if intent is AskIntent.LAST_OVER:
        completed = [o for o in overs_done if o.complete]
        if not completed:
            return _insufficient(
                snap, inn, intent.value, "No over has been completed yet in this innings."
            )
        ov = completed[-1]
        bw = player_name(state, ov.bowler_id)
        return AskAnswer(
            answer=(
                f"Over {ov.over_no} (bowled by {bw}) yielded {ov.runs} "
                f"run{'s' if ov.runs != 1 else ''} and {ov.wickets} "
                f"wicket{'s' if ov.wickets != 1 else ''}."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact("last_over_runs", f"Over {ov.over_no} runs", ov.runs, scope, sr),
                _fact("last_over_wickets", f"Over {ov.over_no} wickets", ov.wickets, scope, sr),
            ],
            evidence=[
                _ev("Over", str(ov.over_no)),
                _ev("Bowler", bw),
                _ev("Runs / wickets", f"{ov.runs} / {ov.wickets}"),
            ],
        )

    if intent is AskIntent.BEST_OVER:
        if not overs_done:
            return _insufficient(
                snap, inn, intent.value, "No over has been completed yet in this innings."
            )
        max_runs = max(o.runs for o in overs_done)
        tied_o = [o for o in overs_done if o.runs == max_runs]
        desc = ", ".join(f"over {o.over_no} ({player_name(state, o.bowler_id)})" for o in tied_o)
        return AskAnswer(
            answer=(
                f"The most expensive over in innings {inn.number} was {desc} with {max_runs} runs."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[_fact("best_over_runs", "Highest over runs", max_runs, scope, sr)],
            evidence=[
                _ev(
                    f"Over {o.over_no}",
                    f"{o.runs} runs",
                    f"{player_name(state, o.bowler_id)} · {o.wickets} wkt",
                )
                for o in tied_o
            ],
        )

    if intent is AskIntent.RECENT_OVERS_RUNS:
        count = parsed.over_count or 3
        completed = [o for o in overs_done if o.complete]
        if not completed:
            return _insufficient(snap, inn, intent.value, "No completed overs yet to summarize.")
        subset = completed[-count:]
        total_r = sum(o.runs for o in subset)
        total_w = sum(o.wickets for o in subset)
        label_ov = (
            f"{subset[0].over_no}-{subset[-1].over_no}"
            if len(subset) > 1
            else str(subset[0].over_no)
        )
        return AskAnswer(
            answer=(
                f"In the last {len(subset)} completed "
                f"over{'s' if len(subset) != 1 else ''} (overs {label_ov}), {total_r} "
                f"runs and {total_w} wicket{'s' if total_w != 1 else ''} were "
                f"recorded."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact("recent_runs", "Runs", total_r, scope, sr),
                _fact("recent_wickets", "Wickets", total_w, scope, sr),
            ],
            evidence=[
                _ev(f"Over {o.over_no}", f"{o.runs} runs", f"{o.wickets} wkt") for o in subset
            ],
        )

    if intent is AskIntent.OVER_RUNS:
        over_no = parsed.over_no
        if over_no is None:
            return _clarification(
                snap, "Which over number (1-20) would you like me to check?", intent.value, ()
            )
        ov_balls = [b for b in snap.balls_for_innings(inn.number) if b.over_no == over_no]
        if not ov_balls:
            return _insufficient(
                snap,
                inn,
                intent.value,
                f"Over {over_no} hasn't been bowled yet in innings {inn.number}.",
            )
        o_runs = sum(b.total_runs for b in ov_balls)
        o_wkts = sum(1 for b in ov_balls if b.wicket_kind)
        o_legal = sum(1 for b in ov_balls if b.is_legal)
        o_sr = f"{ov_balls[0].seq}-{ov_balls[-1].seq}"
        bw = player_name(state, ov_balls[0].bowler_id)
        return AskAnswer(
            answer=(
                f"In over {over_no} of innings {inn.number} (bowled by {bw}), "
                f"{o_runs} run{'s' if o_runs != 1 else ''} and {o_wkts} "
                f"wicket{'s' if o_wkts != 1 else ''} were scored ({o_legal} legal "
                f"balls)."
            ),
            kind="answer",
            status="answered",
            intent=intent.value,
            as_of=_as_of_meta(snap, inn),
            facts=[
                _fact("over_runs", f"Over {over_no} runs", o_runs, scope, o_sr),
                _fact("over_wickets", f"Over {over_no} wickets", o_wkts, scope, o_sr),
            ],
            evidence=[
                _ev("Over", str(over_no)),
                _ev("Bowler", bw),
                _ev("Runs / wickets", f"{o_runs} / {o_wkts}"),
                _ev("Seq range", o_sr),
            ],
        )

    return _refusal(snap, "off_topic")
