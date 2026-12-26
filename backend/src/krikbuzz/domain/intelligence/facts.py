"""Pure deterministic cricket intelligence: facts, highlights, turning points, and chase."""

from typing import Any, Literal

from krikbuzz.domain.ask.facts import BallFactRow
from krikbuzz.domain.cricket.state import (
    LEGAL_BALLS_PER_OVER,
    MAX_LEGAL_BALLS,
    MAX_WICKETS,
    InningsState,
    MatchState,
    MatchStatus,
    ResultType,
)
from krikbuzz.domain.cricket.stats import (
    batting_card,
    best_bowling,
    bowling_card,
    overs_display,
    player_name,
    result_text,
    runs_per_over,
    team_stats,
    top_scorers,
)
from krikbuzz.domain.intelligence.models import (
    ChaseIntelligence,
    HighlightEvent,
    Language,
    PartnershipFacts,
    PhaseBreakdown,
    SummaryFact,
    SummaryFactsBundle,
    TurningPoint,
)

# Documented T20 phase boundaries (1-indexed inclusive over numbers).
_PHASES: tuple[tuple[str, int, int], ...] = (
    ("Powerplay", 1, 6),
    ("Middle overs", 7, 15),
    ("Death overs", 16, 20),
)
MAX_HIGHLIGHTS_RETURNED = 40
MIN_ECON_LEGAL_BALLS = 6


def _innings_balls(balls: tuple[BallFactRow, ...], innings_no: int) -> list[BallFactRow]:
    return [b for b in balls if b.innings == innings_no]


def compute_partnerships(
    state: MatchState,
    innings_no: int,
    balls: tuple[BallFactRow, ...],
) -> tuple[PartnershipFacts, ...]:
    """Reconstruct every partnership from ordered delivery rows; reconciles to team totals."""
    inn = state.innings[innings_no - 1]
    inn_balls = _innings_balls(balls, innings_no)
    if not inn_balls:
        return ()

    parts: list[PartnershipFacts] = []
    wicket_no = 1
    pair_ids: tuple[str, str] = tuple(sorted((inn_balls[0].batter_id, inn_balls[0].non_striker_id)))  # type: ignore[assignment]
    runs_by_batter: dict[str, int] = {pair_ids[0]: 0, pair_ids[1]: 0}
    extras = 0
    total_runs = 0
    legal_balls = 0
    start_score = "0/0"
    start_seq = inn_balls[0].seq
    end_seq = inn_balls[0].seq
    last_score = "0/0"

    for idx, b in enumerate(inn_balls):
        cur_pair = tuple(sorted((b.batter_id, b.non_striker_id)))
        if cur_pair != pair_ids:
            # New pair entered after a prior wicket (if not already flushed).
            pair_ids = cur_pair  # type: ignore[assignment]
            runs_by_batter.setdefault(pair_ids[0], 0)
            runs_by_batter.setdefault(pair_ids[1], 0)

        runs_by_batter[b.batter_id] = runs_by_batter.get(b.batter_id, 0) + b.runs_bat
        extras += b.extra_runs
        total_runs += b.total_runs
        if b.is_legal:
            legal_balls += 1
        end_seq = b.seq
        last_score = f"{b.score_runs}/{b.score_wickets}"

        if b.wicket_kind is not None:
            parts.append(
                PartnershipFacts(
                    wicket_no=wicket_no,
                    innings=innings_no,
                    team_id=inn.batting_team_id,
                    batter_a_id=pair_ids[0],
                    batter_a_name=player_name(state, pair_ids[0]),
                    batter_a_runs=runs_by_batter.get(pair_ids[0], 0),
                    batter_b_id=pair_ids[1],
                    batter_b_name=player_name(state, pair_ids[1]),
                    batter_b_runs=runs_by_batter.get(pair_ids[1], 0),
                    extras=extras,
                    total_runs=total_runs,
                    legal_balls=legal_balls,
                    run_rate=runs_per_over(total_runs, legal_balls),
                    start_score=start_score,
                    end_score=last_score,
                    start_seq=start_seq,
                    end_seq=end_seq,
                    active=False,
                )
            )
            wicket_no += 1
            start_score = last_score
            extras = 0
            total_runs = 0
            legal_balls = 0
            runs_by_batter = {}
            if idx + 1 < len(inn_balls):
                nxt = inn_balls[idx + 1]
                pair_ids = tuple(sorted((nxt.batter_id, nxt.non_striker_id)))  # type: ignore[assignment]
                runs_by_batter = {pair_ids[0]: 0, pair_ids[1]: 0}
                start_seq = nxt.seq
            else:
                pair_ids = ("", "")

    if pair_ids != ("", "") and (total_runs > 0 or legal_balls > 0 or extras > 0 or not parts):
        parts.append(
            PartnershipFacts(
                wicket_no=wicket_no,
                innings=innings_no,
                team_id=inn.batting_team_id,
                batter_a_id=pair_ids[0],
                batter_a_name=player_name(state, pair_ids[0]),
                batter_a_runs=runs_by_batter.get(pair_ids[0], 0),
                batter_b_id=pair_ids[1],
                batter_b_name=player_name(state, pair_ids[1]),
                batter_b_runs=runs_by_batter.get(pair_ids[1], 0),
                extras=extras,
                total_runs=total_runs,
                legal_balls=legal_balls,
                run_rate=runs_per_over(total_runs, legal_balls),
                start_score=start_score,
                end_score=last_score,
                start_seq=start_seq,
                end_seq=end_seq,
                active=inn.ended is None,
            )
        )
    return tuple(parts)


def compute_phases(
    inn: InningsState,
    balls: tuple[BallFactRow, ...],
) -> tuple[PhaseBreakdown, ...]:
    inn_balls = _innings_balls(balls, inn.number)
    by_phase: list[PhaseBreakdown] = []
    for name, start_ov, end_ov in _PHASES:
        slice_balls = [b for b in inn_balls if start_ov <= b.over_no <= end_ov]
        runs = sum(b.total_runs for b in slice_balls)
        wkts = sum(1 for b in slice_balls if b.wicket_kind is not None)
        legal = sum(1 for b in slice_balls if b.is_legal)
        bounds = sum(1 for b in slice_balls if b.boundary in (4, 6))
        dots = sum(1 for b in slice_balls if b.is_legal and b.total_runs == 0)
        status: Literal["completed", "active", "future"]
        if inn.ended is not None and (legal > 0 or inn.over_no >= start_ov):
            status = "completed"
        elif legal == 0 and not slice_balls:
            status = "future"
        elif inn.over_no > end_ov or legal == (end_ov - start_ov + 1) * LEGAL_BALLS_PER_OVER:
            status = "completed"
        else:
            status = "active"
        by_phase.append(
            PhaseBreakdown(
                name=name,
                start_over=start_ov,
                end_over=end_ov,
                status=status,
                runs=runs,
                wickets=wkts,
                legal_balls=legal,
                overs=overs_display(legal),
                run_rate=runs_per_over(runs, legal),
                boundaries=bounds,
                dot_balls=dots,
            )
        )
    return tuple(by_phase)


def compute_chase_intelligence(state: MatchState) -> ChaseIntelligence | None:
    if len(state.innings) < 2:
        return None
    inn = state.innings[1]
    if inn.target is None:
        return None
    stats = team_stats(inn)
    team = state.setup.team(inn.batting_team_id).name
    target = inn.target
    runs_rem = max(0, target - inn.runs)
    balls_rem = max(0, MAX_LEGAL_BALLS - inn.legal_balls)
    wkts_rem = max(0, MAX_WICKETS - inn.wickets)
    rpb = round(runs_rem / balls_rem, 2) if balls_rem > 0 and runs_rem > 0 else None

    completed_overs = [o for o in inn.overs if o.complete]
    last_two = completed_overs[-2:]
    if last_two:
        l2_runs = sum(o.runs for o in last_two)
        l2_balls = sum(o.legal_balls for o in last_two)
        l2_rate = runs_per_over(l2_runs, l2_balls)
    else:
        l2_runs = None
        l2_rate = None

    delta = (
        round(stats.required_run_rate - l2_rate, 2)
        if stats.required_run_rate is not None and l2_rate is not None
        else None
    )
    projected = (
        round(stats.run_rate * 20)
        if stats.run_rate is not None and inn.legal_balls >= 6 and inn.ended is None
        else None
    )

    if inn.legal_balls == 0 and inn.ended is None:
        chase_status: Any = "not_started"
        obs = f"{team} need {target} runs from {MAX_LEGAL_BALLS} balls to win."
    elif state.status is MatchStatus.COMPLETED and state.result is not None:
        if state.result.type is ResultType.WIN_BY_WICKETS:
            chase_status = "won"
            w_u = "wicket" if state.result.margin == 1 else "wickets"
            b_u = "ball" if balls_rem == 1 else "balls"
            obs = (
                f"{team} chased down {target} with {state.result.margin} {w_u} "
                f"and {balls_rem} {b_u} remaining."
            )
        elif state.result.type is ResultType.TIE:
            chase_status = "tied"
            obs = f"Match tied with {team} finishing on {inn.runs}/{inn.wickets} chasing {target}."
        elif wkts_rem == 0:
            chase_status = "all_out"
            obs = f"{team} were bowled out for {inn.runs}, falling {runs_rem} short of {target}."
        else:
            chase_status = "overs_exhausted"
            r_u = "run" if runs_rem == 1 else "runs"
            obs = (
                f"{team} finished on {inn.runs}/{inn.wickets}, {runs_rem} {r_u} short of {target}."
            )
    else:
        chase_status = "in_progress"
        r_u = "run" if runs_rem == 1 else "runs"
        b_u = "ball" if balls_rem == 1 else "balls"
        if stats.required_run_rate is not None and l2_rate is not None:
            obs = (
                f"{runs_rem} {r_u} required from {balls_rem} {b_u}. "
                f"Required run rate is {stats.required_run_rate:.2f}, compared with "
                f"{l2_rate:.2f} over the last {len(last_two)} completed "
                f"over{'s' if len(last_two) != 1 else ''}."
            )
        elif stats.required_run_rate is not None:
            obs = (
                f"{runs_rem} {r_u} required from {balls_rem} {b_u} "
                f"(required rate {stats.required_run_rate:.2f})."
            )
        else:
            obs = f"{runs_rem} {r_u} required from {balls_rem} {b_u}."

    return ChaseIntelligence(
        status=chase_status,
        batting_team=team,
        target=target,
        runs=inn.runs,
        wickets=inn.wickets,
        runs_remaining=runs_rem,
        legal_balls_remaining=balls_rem,
        wickets_remaining=wkts_rem,
        overs=stats.overs,
        current_run_rate=stats.run_rate,
        required_run_rate=stats.required_run_rate,
        runs_per_ball=rpb,
        last_two_overs_runs=l2_runs,
        last_two_overs_rate=l2_rate,
        rate_delta=delta,
        crr_projected_score=projected,
        observation=obs,
    )


def detect_highlights(
    state: MatchState,
    balls: tuple[BallFactRow, ...],
    *,
    innings_filter: int | None = None,
    limit: int = MAX_HIGHLIGHTS_RETURNED,
) -> tuple[HighlightEvent, ...]:
    """Deterministically detect and deduplicate highlights from authoritative deliveries."""
    events: list[HighlightEvent] = []
    cycle = state.cycle_no

    for inn in state.innings:
        if innings_filter is not None and inn.number != innings_filter:
            continue
        inn_balls = _innings_balls(balls, inn.number)
        if not inn_balls:
            continue
        team = state.setup.team(inn.batting_team_id)
        batter_runs: dict[str, int] = {}
        batter_milestones: set[tuple[str, int]] = set()
        bowler_wkts: dict[str, int] = {}
        bowler_streak: dict[str, int] = {}
        bowler_streak_seqs: dict[str, list[int]] = {}
        over_runs: dict[int, int] = {}
        over_wkts: dict[int, list[int]] = {}
        over_legal: dict[int, int] = {}
        over_seqs: dict[int, list[int]] = {}
        team_milestone_hit: set[int] = set()
        prev_boundary_seq: int | None = None
        consecutive_boundaries = 0
        part_runs = 0
        part_milestones: set[int] = set()
        prev_pair: tuple[str, str] | None = None
        pp_emitted = False

        for b in inn_balls:
            score_text = f"{b.score_runs}/{b.score_wickets}"
            b_name = player_name(state, b.batter_id)
            bw_name = player_name(state, b.bowler_id)
            secondary: list[str] = []

            cur_pair = tuple(sorted((b.batter_id, b.non_striker_id)))
            if prev_pair is not None and cur_pair != prev_pair:
                part_runs = 0
                part_milestones.clear()
            prev_pair = cur_pair  # type: ignore[assignment]
            part_runs += b.total_runs

            over_runs[b.over_no] = over_runs.get(b.over_no, 0) + b.total_runs
            over_seqs.setdefault(b.over_no, []).append(b.seq)
            if b.is_legal:
                over_legal[b.over_no] = over_legal.get(b.over_no, 0) + 1

            # Batter milestones (detect crossing by >1 run too).
            prev_r = batter_runs.get(b.batter_id, 0)
            new_r = prev_r + b.runs_bat
            batter_runs[b.batter_id] = new_r
            top_milestone = None
            for m in (150, 100, 50, 25):
                if prev_r < m <= new_r and (b.batter_id, m) not in batter_milestones:
                    batter_milestones.add((b.batter_id, m))
                    if top_milestone is None:
                        top_milestone = m
                    break

            if top_milestone is not None:
                if b.boundary in (4, 6):
                    secondary.append(f"{b.boundary} runs")
                label_m = {
                    150: "150 milestone",
                    100: "Century",
                    50: "Half-century",
                    25: "25 runs",
                }[top_milestone]
                imp = "high" if top_milestone >= 50 else "medium"
                rank = {150: 100, 100: 95, 50: 80, 25: 35}[top_milestone]
                events.append(
                    HighlightEvent(
                        id=f"hl-{cycle}-{b.seq}-m{top_milestone}",
                        cycle=cycle,
                        innings=inn.number,
                        seq=b.seq,
                        label=b.label,
                        kind="milestone",
                        importance=imp,  # type: ignore[arg-type]
                        score=rank,
                        title=f"{b_name} reaches {top_milestone}",
                        description=(
                            f"{b_name} moved to {new_r} runs ({label_m})"
                            f"{f' with a {b.boundary}' if b.boundary in (4, 6) else ''}."
                        ),
                        score_text=score_text,
                        player_id=b.batter_id,
                        player_name=b_name,
                        team_id=team.id,
                        evidence_seqs=(b.seq,),
                        secondary_tags=tuple(secondary),
                    )
                )
            elif b.boundary in (4, 6):
                consecutive_boundaries = (
                    consecutive_boundaries + 1 if prev_boundary_seq is not None else 1
                )
                prev_boundary_seq = b.seq
                rank = 42 if b.boundary == 6 else 25
                sec = ("consecutive_boundary",) if consecutive_boundaries >= 2 else ()
                events.append(
                    HighlightEvent(
                        id=f"hl-{cycle}-{b.seq}-b{b.boundary}",
                        cycle=cycle,
                        innings=inn.number,
                        seq=b.seq,
                        label=b.label,
                        kind="boundary",
                        importance="medium" if b.boundary == 6 else "low",
                        score=rank + (12 if consecutive_boundaries >= 2 else 0),
                        title=(
                            f"{'Six' if b.boundary == 6 else 'Four'} by {b_name}"
                            + (" (back-to-back)" if consecutive_boundaries >= 2 else "")
                        ),
                        description=(
                            f"{b_name} hit {b.boundary} runs off {bw_name}. "
                            f"{team.name} {score_text}."
                        ),
                        score_text=score_text,
                        player_id=b.batter_id,
                        player_name=b_name,
                        team_id=team.id,
                        evidence_seqs=(b.seq,),
                        secondary_tags=sec,
                    )
                )
            elif b.is_legal:
                prev_boundary_seq = None
                consecutive_boundaries = 0

            # Wickets, bowler hauls, and hat-trick.
            if b.wicket_kind is not None:
                out_name = player_name(state, b.player_out_id) if b.player_out_id else b_name
                credited = b.wicket_kind != "run_out"
                over_wkts.setdefault(b.over_no, []).append(b.seq)
                if credited:
                    bw_total = bowler_wkts.get(b.bowler_id, 0) + 1
                    bowler_wkts[b.bowler_id] = bw_total
                    bowler_streak[b.bowler_id] = bowler_streak.get(b.bowler_id, 0) + 1
                    bowler_streak_seqs.setdefault(b.bowler_id, []).append(b.seq)
                    if bowler_streak[b.bowler_id] == 3:
                        events.append(
                            HighlightEvent(
                                id=f"hl-{cycle}-{b.seq}-hattrick",
                                cycle=cycle,
                                innings=inn.number,
                                seq=b.seq,
                                label=b.label,
                                kind="milestone",
                                importance="high",
                                score=98,
                                title=f"Hat-trick for {bw_name}",
                                description=(
                                    f"{bw_name} took three consecutive credited wickets, "
                                    f"dismissing {out_name} ({b.wicket_kind.replace('_', ' ')})."
                                ),
                                score_text=score_text,
                                player_id=b.bowler_id,
                                player_name=bw_name,
                                team_id=inn.bowling_team_id,
                                evidence_seqs=tuple(bowler_streak_seqs[b.bowler_id][-3:]),
                            )
                        )
                    elif bw_total in (3, 5):
                        events.append(
                            HighlightEvent(
                                id=f"hl-{cycle}-{b.seq}-bw{bw_total}",
                                cycle=cycle,
                                innings=inn.number,
                                seq=b.seq,
                                label=b.label,
                                kind="milestone",
                                importance="high",
                                score=92 if bw_total == 5 else 72,
                                title=f"{bw_name} reaches {bw_total} wickets",
                                description=(
                                    f"{bw_name} dismissed {out_name} "
                                    f"({b.wicket_kind.replace('_', ' ')}) for wicket #{bw_total}."
                                ),
                                score_text=score_text,
                                player_id=b.bowler_id,
                                player_name=bw_name,
                                team_id=inn.bowling_team_id,
                                evidence_seqs=(b.seq,),
                            )
                        )
                kind_label = b.wicket_kind.replace("_", " ")
                desc = (
                    f"{out_name} was run out. {team.name} {score_text}."
                    if not credited
                    else (
                        f"{out_name} dismissed ({kind_label}) by {bw_name}. "
                        f"{team.name} {score_text}."
                    )
                )
                events.append(
                    HighlightEvent(
                        id=f"hl-{cycle}-{b.seq}-wkt",
                        cycle=cycle,
                        innings=inn.number,
                        seq=b.seq,
                        label=b.label,
                        kind="wicket",
                        importance="high",
                        score=65,
                        title=f"Wicket: {out_name} ({kind_label})",
                        description=desc,
                        score_text=score_text,
                        player_id=b.player_out_id or b.batter_id,
                        player_name=out_name,
                        team_id=team.id,
                        evidence_seqs=(b.seq,),
                    )
                )
                part_runs = 0
                part_milestones.clear()
            elif b.is_legal:
                bowler_streak[b.bowler_id] = 0
                bowler_streak_seqs[b.bowler_id] = []

            # Partnership milestones.
            for pm in (100, 50):
                if part_runs >= pm and pm not in part_milestones:
                    part_milestones.add(pm)
                    events.append(
                        HighlightEvent(
                            id=f"hl-{cycle}-{b.seq}-p{pm}",
                            cycle=cycle,
                            innings=inn.number,
                            seq=b.seq,
                            label=b.label,
                            kind="partnership",
                            importance="high" if pm == 100 else "medium",
                            score=84 if pm == 100 else 68,
                            title=f"{pm}-run partnership",
                            description=(
                                f"{player_name(state, cur_pair[0])} and "
                                f"{player_name(state, cur_pair[1])} passed {pm} runs together."
                            ),
                            score_text=score_text,
                            team_id=team.id,
                            evidence_seqs=(b.seq,),
                        )
                    )
                    break

            # Team score milestones.
            for tm in (200, 150, 100, 50):
                if b.score_runs >= tm and tm not in team_milestone_hit:
                    team_milestone_hit.add(tm)
                    events.append(
                        HighlightEvent(
                            id=f"hl-{cycle}-{b.seq}-t{tm}",
                            cycle=cycle,
                            innings=inn.number,
                            seq=b.seq,
                            label=b.label,
                            kind="milestone",
                            importance="medium",
                            score=55 if tm >= 150 else 40,
                            title=f"{team.name} reach {tm}",
                            description=f"{team.name} reached {score_text} at {b.label}.",
                            score_text=score_text,
                            team_id=team.id,
                            evidence_seqs=(b.seq,),
                        )
                    )

            # Completed over checks (maiden, expensive over >=15, 2+ wickets, end of powerplay).
            if b.is_legal and over_legal.get(b.over_no, 0) == LEGAL_BALLS_PER_OVER:
                ov_r = over_runs.get(b.over_no, 0)
                ov_w = len(over_wkts.get(b.over_no, []))
                ov_sq = tuple(over_seqs.get(b.over_no, []))
                if ov_r == 0:
                    events.append(
                        HighlightEvent(
                            id=f"hl-{cycle}-{b.seq}-maiden",
                            cycle=cycle,
                            innings=inn.number,
                            seq=b.seq,
                            label=f"{b.over_no}.0",
                            kind="over",
                            importance="medium",
                            score=62,
                            title=f"Maiden over by {bw_name}",
                            description=f"Over {b.over_no} conceded 0 runs from 6 legal balls.",
                            score_text=score_text,
                            player_id=b.bowler_id,
                            player_name=bw_name,
                            team_id=inn.bowling_team_id,
                            evidence_seqs=ov_sq,
                        )
                    )
                elif ov_r >= 15:
                    events.append(
                        HighlightEvent(
                            id=f"hl-{cycle}-{b.seq}-bigov",
                            cycle=cycle,
                            innings=inn.number,
                            seq=b.seq,
                            label=f"{b.over_no}.0",
                            kind="over",
                            importance="high",
                            score=70,
                            title=f"{ov_r}-run over in Over {b.over_no}",
                            description=(
                                f"{team.name} scored {ov_r} runs off {bw_name} in Over {b.over_no}."
                            ),
                            score_text=score_text,
                            player_id=b.bowler_id,
                            player_name=bw_name,
                            team_id=team.id,
                            evidence_seqs=ov_sq,
                        )
                    )
                if ov_w >= 2:
                    events.append(
                        HighlightEvent(
                            id=f"hl-{cycle}-{b.seq}-2wov",
                            cycle=cycle,
                            innings=inn.number,
                            seq=b.seq,
                            label=f"{b.over_no}.0",
                            kind="over",
                            importance="high",
                            score=78,
                            title=f"{ov_w} wickets in Over {b.over_no}",
                            description=f"{ov_w} wickets fell in Over {b.over_no} for {ov_r} runs.",
                            score_text=score_text,
                            team_id=inn.bowling_team_id,
                            evidence_seqs=tuple(over_wkts[b.over_no]),
                        )
                    )
                if b.over_no == 6 and not pp_emitted:
                    pp_emitted = True
                    events.append(
                        HighlightEvent(
                            id=f"hl-{cycle}-{b.seq}-ppend",
                            cycle=cycle,
                            innings=inn.number,
                            seq=b.seq,
                            label="6.0",
                            kind="over",
                            importance="medium",
                            score=48,
                            title="End of Powerplay",
                            description=f"{team.name} finished the powerplay at {score_text}.",
                            score_text=score_text,
                            team_id=team.id,
                            evidence_seqs=(b.seq,),
                        )
                    )

        # Innings end & match result.
        last_b = inn_balls[-1]
        if inn.ended is not None:
            final_text = result_text(state) if inn.number == 2 else None
            if final_text and state.status is MatchStatus.COMPLETED:
                events.append(
                    HighlightEvent(
                        id=f"hl-{cycle}-{last_b.seq}-result",
                        cycle=cycle,
                        innings=inn.number,
                        seq=last_b.seq,
                        label=last_b.label,
                        kind="result",
                        importance="high",
                        score=110,
                        title=final_text,
                        description=(
                            f"Match ended at {last_b.score_runs}/{last_b.score_wickets} "
                            f"({last_b.label})."
                        ),
                        score_text=f"{last_b.score_runs}/{last_b.score_wickets}",
                        team_id=state.result.winner_id if state.result else None,
                        evidence_seqs=(last_b.seq,),
                    )
                )
            else:
                events.append(
                    HighlightEvent(
                        id=f"hl-{cycle}-{last_b.seq}-innend",
                        cycle=cycle,
                        innings=inn.number,
                        seq=last_b.seq,
                        label=last_b.label,
                        kind="result",
                        importance="high",
                        score=86,
                        title=f"Innings {inn.number} complete",
                        description=(
                            f"{team.name} finished on "
                            f"{inn.runs}/{inn.wickets} ({overs_display(inn.legal_balls)})."
                        ),
                        score_text=f"{inn.runs}/{inn.wickets}",
                        team_id=team.id,
                        evidence_seqs=(last_b.seq,),
                    )
                )

    # Deduplicate by id and return most recent up to limit (preserving high-importance items first
    # if truncated).
    dedup: dict[str, HighlightEvent] = {}
    for ev in events:
        dedup[ev.id] = ev
    items = list(dedup.values())
    if len(items) > limit:
        top = sorted(items, key=lambda e: (-e.score, -e.seq))[:limit]
        items = sorted(top, key=lambda e: e.seq)
    else:
        items.sort(key=lambda e: e.seq)
    return tuple(items)


def detect_turning_points(
    state: MatchState,
    balls: tuple[BallFactRow, ...],
    *,
    innings_filter: int | None = None,
    limit: int = 5,
) -> tuple[TurningPoint, ...]:
    """Explainable heuristic turning points (clearly labeled analytical observations)."""
    points: list[TurningPoint] = []
    cycle = state.cycle_no

    for inn in state.innings:
        if innings_filter is not None and inn.number != innings_filter:
            continue
        inn_balls = _innings_balls(balls, inn.number)
        if not inn_balls:
            continue
        team = state.setup.team(inn.batting_team_id).name

        # 1. Wicket clusters: >=2 wickets within 3 overs (<=18 legal balls) and <=20 runs.
        wkt_balls = [b for b in inn_balls if b.wicket_kind is not None]
        legal_idx_by_seq: dict[int, int] = {}
        legal_seen = 0
        for b in inn_balls:
            if b.is_legal:
                legal_seen += 1
            legal_idx_by_seq[b.seq] = legal_seen

        used_cluster_overs: set[int] = set()
        for i in range(len(wkt_balls)):
            cluster = [wkt_balls[i]]
            start_l = legal_idx_by_seq[wkt_balls[i].seq]
            for j in range(i + 1, len(wkt_balls)):
                if legal_idx_by_seq[wkt_balls[j].seq] - start_l <= 18:
                    cluster.append(wkt_balls[j])
                else:
                    break
            if len(cluster) >= 2 and cluster[0].over_no not in used_cluster_overs:
                span = [b for b in inn_balls if cluster[0].seq <= b.seq <= cluster[-1].seq]
                span_runs = sum(b.total_runs for b in span)
                if len(cluster) >= 3 or span_runs <= 20:
                    used_cluster_overs.add(cluster[0].over_no)
                    w_cnt = len(cluster)
                    ov_lbl = (
                        f"Over {cluster[0].over_no}"
                        if cluster[0].over_no == cluster[-1].over_no
                        else f"Overs {cluster[0].over_no}-{cluster[-1].over_no}"
                    )
                    ov_prep = "in" if cluster[0].over_no == cluster[-1].over_no else "across"
                    points.append(
                        TurningPoint(
                            id=f"tp-{cycle}-{inn.number}-wc-{cluster[0].seq}",
                            cycle=cycle,
                            innings=inn.number,
                            from_seq=cluster[0].seq,
                            to_seq=cluster[-1].seq,
                            overs_label=ov_lbl,
                            category="wicket_cluster",
                            title=f"{w_cnt} wickets fell in {ov_lbl}",
                            description=(
                                f"{team} lost {w_cnt} wickets {ov_prep} {ov_lbl} while adding "
                                f"{span_runs} run{'s' if span_runs != 1 else ''}."
                            ),
                            reason=(
                                "Heuristic: >=2 wickets within 18 legal balls conceding "
                                "<=20 runs (or >=3 wickets)."
                            ),
                            metric_label=f"{w_cnt} wkts / {span_runs} runs",
                            importance_score=75 + w_cnt * 10,
                        )
                    )

        # 2. Partnership breakthroughs (>=40 runs broken by a wicket).
        for p in compute_partnerships(state, inn.number, balls):
            if not p.active and p.total_runs >= 40:
                points.append(
                    TurningPoint(
                        id=f"tp-{cycle}-{inn.number}-pb-{p.end_seq}",
                        cycle=cycle,
                        innings=inn.number,
                        from_seq=p.start_seq,
                        to_seq=p.end_seq,
                        overs_label=f"End {p.end_score}",
                        category="partnership_breakthrough",
                        title=f"{p.total_runs}-run partnership ended",
                        description=(
                            f"The {p.total_runs}-run stand between {p.batter_a_name} and "
                            f"{p.batter_b_name} ({p.legal_balls} legal balls) ended at "
                            f"{p.end_score}."
                        ),
                        reason="Heuristic: wicket breaking a partnership of 40 or more runs.",
                        metric_label=f"{p.total_runs} runs ({p.legal_balls}b)",
                        importance_score=55 + min(40, p.total_runs // 2),
                    )
                )

        # 3. High-output completed overs (>=15 runs).
        for o in inn.overs:
            if o.complete and o.runs >= 15:
                ov_balls = [b for b in inn_balls if b.over_no == o.over_no]
                if ov_balls:
                    points.append(
                        TurningPoint(
                            id=f"tp-{cycle}-{inn.number}-ov-{o.over_no}",
                            cycle=cycle,
                            innings=inn.number,
                            from_seq=ov_balls[0].seq,
                            to_seq=ov_balls[-1].seq,
                            overs_label=f"Over {o.over_no}",
                            category="big_over",
                            title=f"Momentum surge in Over {o.over_no}",
                            description=(
                                f"{team} collected {o.runs} runs in Over {o.over_no} "
                                f"({o.wickets} wicket{'s' if o.wickets != 1 else ''})."
                            ),
                            reason="Heuristic: completed over scoring 15 or more runs.",
                            metric_label=f"{o.runs} runs",
                            importance_score=50 + min(30, o.runs),
                        )
                    )

        # 4. Boundary drought (>=18 consecutive legal balls without a 4 or 6).
        drought_legal = 0
        drought_start: BallFactRow | None = None
        for b in inn_balls:
            if b.boundary in (4, 6):
                if drought_legal >= 18 and drought_start is not None:
                    points.append(
                        TurningPoint(
                            id=f"tp-{cycle}-{inn.number}-dr-{drought_start.seq}",
                            cycle=cycle,
                            innings=inn.number,
                            from_seq=drought_start.seq,
                            to_seq=b.seq,
                            overs_label=f"Overs {drought_start.over_no}-{b.over_no}",
                            category="boundary_drought",
                            title=f"{drought_legal}-ball boundary drought",
                            description=(
                                f"{team} went {drought_legal} legal balls without a boundary "
                                f"between Overs {drought_start.over_no} and {b.over_no}."
                            ),
                            reason="Heuristic: 18 or more legal balls with no four or six.",
                            metric_label=f"{drought_legal} legal balls",
                            importance_score=45,
                        )
                    )
                drought_legal = 0
                drought_start = None
            elif b.is_legal:
                if drought_start is None:
                    drought_start = b
                drought_legal += 1

    points.sort(key=lambda p: (-p.importance_score, -p.to_seq))
    return tuple(points[:limit])


def build_player_insights(state: MatchState, innings_no: int) -> dict[str, Any]:
    inn = state.innings[innings_no - 1]
    stats = team_stats(inn)
    bc = batting_card(state, inn)
    bw = bowling_card(state, inn)

    top_b_ids = top_scorers(inn)
    top_bat = None
    if top_b_ids:
        row = next(r for r in bc if r.player_id == top_b_ids[0])
        pct_share = round(100 * row.runs / stats.runs, 1) if stats.runs > 0 else 0.0
        top_bat = {
            "id": row.player_id,
            "name": row.name,
            "runs": row.runs,
            "balls": row.balls,
            "fours": row.fours,
            "sixes": row.sixes,
            "strikeRate": row.strike_rate,
            "dismissal": row.dismissal,
            "teamSharePct": pct_share,
            "tied": len(top_b_ids) > 1,
        }

    top_bw_ids = best_bowling(inn)
    top_bowl = None
    if top_bw_ids:
        row_bw = next(r for r in bw if r.player_id == top_bw_ids[0])
        top_bowl = {
            "id": row_bw.player_id,
            "name": row_bw.name,
            "wickets": row_bw.wickets,
            "runs": row_bw.runs,
            "overs": row_bw.overs,
            "legalBalls": row_bw.legal_balls,
            "maidens": row_bw.maidens,
            "economy": row_bw.economy,
            "dotBalls": row_bw.dot_balls,
            "tied": len(top_bw_ids) > 1,
        }

    elig_econ = [r for r in bw if r.legal_balls >= MIN_ECON_LEGAL_BALLS and r.economy is not None]
    most_econ = None
    if elig_econ:
        best_e = min(elig_econ, key=lambda r: (r.economy or 999.0, -r.legal_balls, r.runs))
        most_econ = {
            "id": best_e.player_id,
            "name": best_e.name,
            "economy": best_e.economy,
            "overs": best_e.overs,
            "runs": best_e.runs,
            "wickets": best_e.wickets,
            "minLegalBalls": MIN_ECON_LEGAL_BALLS,
        }

    most_bounds = max(bc, key=lambda r: (r.fours + r.sixes, r.sixes, r.runs), default=None)
    bounds_leader = (
        {
            "id": most_bounds.player_id,
            "name": most_bounds.name,
            "fours": most_bounds.fours,
            "sixes": most_bounds.sixes,
            "total": most_bounds.fours + most_bounds.sixes,
        }
        if most_bounds and (most_bounds.fours + most_bounds.sixes) > 0
        else None
    )

    return {
        "topBatter": top_bat,
        "topBowler": top_bowl,
        "mostEconomicalBowler": most_econ,
        "mostBoundaries": bounds_leader,
    }


def _collect_numbers_from_text(text: str) -> set[str]:
    import re

    return set(re.findall(r"\d+(?:\.\d+)?", text))


def build_summary_facts(
    state: MatchState,
    balls: tuple[BallFactRow, ...],
    *,
    summary_type: str,
    innings_no: int,
    source_seq: int,
) -> SummaryFactsBundle:
    """Build the authoritative `SummaryFactsBundle` for a completed match or innings (G2)."""
    cycle = state.cycle_no
    team_names = (state.setup.team_a.name, state.setup.team_b.name)
    player_names = tuple(p.name for p in (*state.setup.team_a.players, *state.setup.team_b.players))
    allowed_nums: set[str] = {str(cycle), "1", "2", "3", "4", "6", "20", "120"}
    allowed_milestones: set[str] = set()
    facts: list[SummaryFact] = []

    if summary_type == "match":
        inn1 = state.innings[0]
        inn2 = state.innings[1]
        t1_name = state.setup.team(inn1.batting_team_id).name
        t2_name = state.setup.team(inn2.batting_team_id).name
        s1 = team_stats(inn1)
        s2 = team_stats(inn2)
        res_text = result_text(state)
        winner_name = (
            state.setup.team(state.result.winner_id).name
            if state.result and state.result.winner_id
            else None
        )
        completed = state.status is MatchStatus.COMPLETED
        scores: dict[str, Any] = {
            "innings1": {
                "team": t1_name,
                "runs": inn1.runs,
                "wickets": inn1.wickets,
                "overs": s1.overs,
                "legalBalls": inn1.legal_balls,
                "runRate": s1.run_rate,
            },
            "innings2": {
                "team": t2_name,
                "runs": inn2.runs,
                "wickets": inn2.wickets,
                "overs": s2.overs,
                "legalBalls": inn2.legal_balls,
                "runRate": s2.run_rate,
                "target": inn2.target,
            },
        }
        highlights = detect_highlights(state, balls, limit=30)
        turning = detect_turning_points(state, balls, limit=4)

        # Pick strongest overall batter and bowler across both innings.
        ins1 = build_player_insights(state, 1)
        ins2 = build_player_insights(state, 2)
        b_cands = [x for x in (ins1["topBatter"], ins2["topBatter"]) if x]
        bw_cands = [x for x in (ins1["topBowler"], ins2["topBowler"]) if x]
        top_bat = max(b_cands, key=lambda x: (x["runs"], -x["balls"]), default=None)
        top_bowl = max(bw_cands, key=lambda x: (x["wickets"], -x["runs"]), default=None)

        all_parts = list(compute_partnerships(state, 1, balls)) + list(
            compute_partnerships(state, 2, balls)
        )
        best_part_obj = max(all_parts, key=lambda p: p.total_runs, default=None)
        best_part = best_part_obj.to_dict() if best_part_obj else None

        all_ovs = [(1, o) for o in inn1.overs if o.complete] + [
            (2, o) for o in inn2.overs if o.complete
        ]
        big_ov_pair = max(all_ovs, key=lambda pair: pair[1].runs, default=None)
        big_ov = (
            {
                "innings": big_ov_pair[0],
                "over": big_ov_pair[1].over_no,
                "runs": big_ov_pair[1].runs,
                "wickets": big_ov_pair[1].wickets,
            }
            if big_ov_pair
            else None
        )

        # Assemble ranked G2 candidate facts.
        if res_text:
            facts.append(
                SummaryFact(
                    fact_key="result",
                    category="result",
                    text=(
                        f"{res_text}. {t1_name} {inn1.runs}/{inn1.wickets} ({s1.overs}), "
                        f"{t2_name} {inn2.runs}/{inn2.wickets} ({s2.overs})."
                    ),
                    numeric_values=(
                        str(inn1.runs),
                        str(inn1.wickets),
                        s1.overs,
                        str(inn2.runs),
                        str(inn2.wickets),
                        s2.overs,
                    ),
                    entity_names=team_names,
                )
            )
        if top_bat:
            facts.append(
                SummaryFact(
                    fact_key="top_batter",
                    category="batting",
                    text=(
                        f"{top_bat['name']} led the scoring with {top_bat['runs']} "
                        f"off {top_bat['balls']} balls "
                        f"({top_bat['fours']} fours, {top_bat['sixes']} sixes)."
                    ),
                    numeric_values=(
                        str(top_bat["runs"]),
                        str(top_bat["balls"]),
                        str(top_bat["fours"]),
                        str(top_bat["sixes"]),
                    ),
                    entity_names=(top_bat["name"],),
                )
            )
            if top_bat["runs"] >= 100:
                allowed_milestones.update({"century", "hundred", "half-century", "fifty"})
            elif top_bat["runs"] >= 50:
                allowed_milestones.update({"half-century", "fifty"})
        if top_bowl:
            facts.append(
                SummaryFact(
                    fact_key="top_bowler",
                    category="bowling",
                    text=(
                        f"{top_bowl['name']} took {top_bowl['wickets']} "
                        f"wicket{'s' if top_bowl['wickets'] != 1 else ''} for "
                        f"{top_bowl['runs']} runs in {top_bowl['overs']} overs."
                    ),
                    numeric_values=(
                        str(top_bowl["wickets"]),
                        str(top_bowl["runs"]),
                        str(top_bowl["overs"]),
                    ),
                    entity_names=(top_bowl["name"],),
                )
            )
            if top_bowl["wickets"] >= 5:
                allowed_milestones.update({"five-for", "fifer", "five-wicket"})
        if best_part_obj and best_part_obj.total_runs >= 10:
            facts.append(
                SummaryFact(
                    fact_key="best_partnership",
                    category="partnership",
                    text=(
                        f"{best_part_obj.batter_a_name} and {best_part_obj.batter_b_name} "
                        f"added {best_part_obj.total_runs} runs in {best_part_obj.legal_balls} "
                        f"legal balls."
                    ),
                    numeric_values=(
                        str(best_part_obj.total_runs),
                        str(best_part_obj.legal_balls),
                    ),
                    entity_names=(best_part_obj.batter_a_name, best_part_obj.batter_b_name),
                    evidence_seqs=(best_part_obj.start_seq, best_part_obj.end_seq),
                )
            )
        if big_ov:
            facts.append(
                SummaryFact(
                    fact_key="big_over",
                    category="over",
                    text=(
                        f"Over {big_ov['over']} of innings {big_ov['innings']} produced "
                        f"{big_ov['runs']} runs."
                    ),
                    numeric_values=(str(big_ov["over"]), str(big_ov["runs"])),
                    entity_names=team_names,
                )
            )
        for idx, tp in enumerate(turning[:2]):
            facts.append(
                SummaryFact(
                    fact_key=f"turning_point_{idx + 1}",
                    category="turning_point",
                    text=tp.description,
                    numeric_values=tuple(sorted(_collect_numbers_from_text(tp.description))),
                    entity_names=team_names,
                    evidence_seqs=(tp.from_seq, tp.to_seq),
                )
            )

        for f in facts:
            allowed_nums.update(f.numeric_values)
            allowed_nums.update(_collect_numbers_from_text(f.text))
        for val in (
            inn1.runs,
            inn1.wickets,
            inn2.runs,
            inn2.wickets,
            inn2.target or 0,
            state.result.margin if state.result and state.result.margin else 0,
            state.result.balls_remaining if state.result and state.result.balls_remaining else 0,
        ):
            allowed_nums.add(str(val))
        allowed_nums.update({s1.overs, s2.overs})

        return SummaryFactsBundle(
            cycle=cycle,
            summary_type="match",
            innings=0,
            source_seq=source_seq,
            completed=completed,
            team_names=team_names,
            player_names=player_names,
            batting_team=t2_name,
            bowling_team=t1_name,
            scores=scores,
            winner=winner_name,
            result_type=state.result.type.value if state.result else None,
            margin=state.result.margin if state.result else None,
            balls_remaining=state.result.balls_remaining if state.result else None,
            target=inn2.target,
            result_text=res_text,
            top_batter=top_bat,
            top_bowler=top_bowl,
            best_partnership=best_part,
            most_productive_over=big_ov,
            most_economical_bowler=None,
            facts=tuple(facts),
            highlights=highlights,
            turning_points=turning,
            allowed_numbers=frozenset(allowed_nums),
            allowed_milestones=frozenset(allowed_milestones),
        )

    # Single-innings bundle (1 or 2).
    inn = state.innings[innings_no - 1]
    stats = team_stats(inn)
    bat_team = state.setup.team(inn.batting_team_id).name
    bowl_team = state.setup.team(inn.bowling_team_id).name
    insights = build_player_insights(state, innings_no)
    parts = compute_partnerships(state, innings_no, balls)
    best_part_obj = max(parts, key=lambda p: p.total_runs, default=None)
    big_ov_obj = max((o for o in inn.overs if o.complete), key=lambda o: o.runs, default=None)
    big_ov = (
        {
            "innings": innings_no,
            "over": big_ov_obj.over_no,
            "runs": big_ov_obj.runs,
            "wickets": big_ov_obj.wickets,
        }
        if big_ov_obj
        else None
    )
    highlights = detect_highlights(state, balls, innings_filter=innings_no, limit=25)
    turning = detect_turning_points(state, balls, innings_filter=innings_no, limit=3)

    if any(h.title.startswith("Hat-trick") for h in highlights):
        allowed_milestones.add("hat-trick")

    if innings_no == 1:
        target_val = inn.runs + 1 if inn.ended is not None else None
        score_text = (
            f"{bat_team} posted {inn.runs}/{inn.wickets} in {stats.overs} overs "
            f"(target {target_val})."
            if inn.ended is not None
            else f"{bat_team} are {inn.runs}/{inn.wickets} after {stats.overs} overs."
        )
    else:
        target_val = inn.target
        res_t = result_text(state)
        score_text = (
            res_t
            if res_t
            else f"{bat_team} are {inn.runs}/{inn.wickets} after {stats.overs} overs "
            f"chasing {target_val}."
        )

    facts.append(
        SummaryFact(
            fact_key="innings_score",
            category="score",
            text=score_text,
            numeric_values=(
                str(inn.runs),
                str(inn.wickets),
                stats.overs,
                str(stats.run_rate or 0),
                *([] if target_val is None else [str(target_val)]),
            ),
            entity_names=(bat_team, bowl_team),
        )
    )
    top_bat = insights["topBatter"]
    if top_bat:
        facts.append(
            SummaryFact(
                fact_key="top_batter",
                category="batting",
                text=(
                    f"{top_bat['name']} scored {top_bat['runs']} off {top_bat['balls']} balls "
                    f"({top_bat['fours']} fours, {top_bat['sixes']} sixes)."
                ),
                numeric_values=(
                    str(top_bat["runs"]),
                    str(top_bat["balls"]),
                    str(top_bat["fours"]),
                    str(top_bat["sixes"]),
                ),
                entity_names=(top_bat["name"],),
            )
        )
        if top_bat["runs"] >= 100:
            allowed_milestones.update({"century", "hundred", "half-century", "fifty"})
        elif top_bat["runs"] >= 50:
            allowed_milestones.update({"half-century", "fifty"})
    top_bowl = insights["topBowler"]
    if top_bowl:
        facts.append(
            SummaryFact(
                fact_key="top_bowler",
                category="bowling",
                text=(
                    f"{top_bowl['name']} took {top_bowl['wickets']} "
                    f"wicket{'s' if top_bowl['wickets'] != 1 else ''} for "
                    f"{top_bowl['runs']} runs in {top_bowl['overs']} overs."
                ),
                numeric_values=(
                    str(top_bowl["wickets"]),
                    str(top_bowl["runs"]),
                    str(top_bowl["overs"]),
                ),
                entity_names=(top_bowl["name"],),
            )
        )
        if top_bowl["wickets"] >= 5:
            allowed_milestones.update({"five-for", "fifer", "five-wicket"})
    if best_part_obj and best_part_obj.total_runs >= 10:
        facts.append(
            SummaryFact(
                fact_key="best_partnership",
                category="partnership",
                text=(
                    f"{best_part_obj.batter_a_name} and {best_part_obj.batter_b_name} "
                    f"put on {best_part_obj.total_runs} runs."
                ),
                numeric_values=(str(best_part_obj.total_runs), str(best_part_obj.legal_balls)),
                entity_names=(best_part_obj.batter_a_name, best_part_obj.batter_b_name),
            )
        )
    if big_ov:
        facts.append(
            SummaryFact(
                fact_key="big_over",
                category="over",
                text=f"Over {big_ov['over']} yielded {big_ov['runs']} runs.",
                numeric_values=(str(big_ov["over"]), str(big_ov["runs"])),
                entity_names=(bat_team,),
            )
        )
    facts.append(
        SummaryFact(
            fact_key="boundaries_extras",
            category="boundaries",
            text=(
                f"{bat_team} hit {stats.fours} four{'s' if stats.fours != 1 else ''} and "
                f"{stats.sixes} six{'es' if stats.sixes != 1 else ''} with "
                f"{stats.extras_total} extra{'s' if stats.extras_total != 1 else ''}."
            ),
            numeric_values=(str(stats.fours), str(stats.sixes), str(stats.extras_total)),
            entity_names=(bat_team,),
        )
    )

    for f in facts:
        allowed_nums.update(f.numeric_values)
        allowed_nums.update(_collect_numbers_from_text(f.text))
    allowed_nums.update(
        {
            str(inn.runs),
            str(inn.wickets),
            stats.overs,
            str(inn.legal_balls),
            str(stats.fours),
            str(stats.sixes),
            str(stats.extras_total),
        }
    )
    if target_val is not None:
        allowed_nums.add(str(target_val))
    if stats.run_rate is not None:
        allowed_nums.add(f"{stats.run_rate:.2f}")
        allowed_nums.add(str(stats.run_rate))
    if state.result and innings_no == 2:
        if state.result.margin is not None:
            allowed_nums.add(str(state.result.margin))
        if state.result.balls_remaining is not None:
            allowed_nums.add(str(state.result.balls_remaining))

    return SummaryFactsBundle(
        cycle=cycle,
        summary_type="innings",
        innings=innings_no,
        source_seq=source_seq,
        completed=inn.ended is not None,
        team_names=team_names,
        player_names=player_names,
        batting_team=bat_team,
        bowling_team=bowl_team,
        scores={
            "runs": inn.runs,
            "wickets": inn.wickets,
            "overs": stats.overs,
            "legalBalls": inn.legal_balls,
            "runRate": stats.run_rate,
            "target": target_val,
            "fours": stats.fours,
            "sixes": stats.sixes,
            "extras": stats.extras_total,
            "ended": inn.ended.value if inn.ended else None,
        },
        winner=(
            state.setup.team(state.result.winner_id).name
            if innings_no == 2 and state.result and state.result.winner_id
            else None
        ),
        result_type=state.result.type.value if innings_no == 2 and state.result else None,
        margin=state.result.margin if innings_no == 2 and state.result else None,
        balls_remaining=state.result.balls_remaining if innings_no == 2 and state.result else None,
        target=target_val,
        result_text=result_text(state) if innings_no == 2 else None,
        top_batter=top_bat,
        top_bowler=top_bowl,
        best_partnership=best_part_obj.to_dict() if best_part_obj else None,
        most_productive_over=big_ov,
        most_economical_bowler=insights["mostEconomicalBowler"],
        facts=tuple(facts),
        highlights=highlights,
        turning_points=turning,
        allowed_numbers=frozenset(allowed_nums),
        allowed_milestones=frozenset(allowed_milestones),
    )


def build_catch_up(
    state: MatchState,
    balls: tuple[BallFactRow, ...],
    *,
    since_seq: int | None = None,
    since_cycle: int | None = None,
    last_overs: int | None = None,
    last_balls: int | None = None,
    current_innings_only: bool = False,
    language: Language = "en",
    previous_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute an authoritative Catch Me Up delta without mixing match cycles."""
    cycle = state.cycle_no
    inn = state.current_innings
    bat_team = state.setup.team(inn.batting_team_id).name

    # Never compare delivery numbers across unrelated match cycles.
    if since_cycle is not None and since_cycle != cycle:
        return {
            "cycle": cycle,
            "cycleChanged": True,
            "previousCycle": since_cycle,
            "previousResult": previous_result,
            "rangeLabel": f"Match {cycle} (new match)",
            "deliveries": len(balls),
            "blocks": [],
            "highlights": [h.to_dict() for h in detect_highlights(state, balls, limit=8)],
            "narrative": _cycle_change_text(cycle, bat_team, inn, previous_result, language),
            "language": language,
            "source": "deterministic",
            "asOfSeq": balls[-1].seq if balls else 0,
        }

    selected: list[BallFactRow]
    range_label: str
    if last_balls is not None and last_balls > 0:
        selected = list(balls[-last_balls:])
        range_label = f"Last {len(selected)} deliver{'y' if len(selected) == 1 else 'ies'}"
    elif last_overs is not None and last_overs > 0:
        inn_balls = _innings_balls(balls, inn.number)
        if inn_balls:
            latest_ov = max(b.over_no for b in inn_balls)
            start_ov = max(1, latest_ov - last_overs + 1)
            selected = [b for b in inn_balls if b.over_no >= start_ov]
        else:
            selected = []
        range_label = f"Last {last_overs} over{'s' if last_overs != 1 else ''}"
    elif current_innings_only:
        selected = _innings_balls(balls, inn.number)
        range_label = f"Innings {inn.number} recap"
    elif since_seq is not None:
        selected = [b for b in balls if b.seq > since_seq]
        range_label = "Since your last visit"
    else:
        inn_balls = _innings_balls(balls, inn.number)
        selected = list(inn_balls[-18:])
        range_label = "Recent action"

    if not selected:
        ov_now = overs_display(inn.legal_balls)
        msg = {
            "en": f"You are fully caught up. {bat_team} are {inn.runs}/{inn.wickets} ({ov_now}).",
            "hi": f"आप पूरी तरह अपडेट हैं। {bat_team} {inn.runs}/{inn.wickets} ({ov_now}) पर है।",
            "hinglish": (
                f"Aap poori tarah caught up hain. "
                f"{bat_team} {inn.runs}/{inn.wickets} ({ov_now}) par hai."
            ),
        }[language]
        return {
            "cycle": cycle,
            "cycleChanged": False,
            "previousCycle": None,
            "previousResult": None,
            "rangeLabel": range_label,
            "deliveries": 0,
            "blocks": [],
            "highlights": [],
            "narrative": msg,
            "language": language,
            "source": "deterministic",
            "asOfSeq": balls[-1].seq if balls else 0,
        }

    # Group strictly by innings so scores are never mixed across innings.
    blocks: list[dict[str, Any]] = []
    by_inn: dict[int, list[BallFactRow]] = {}
    for b in selected:
        by_inn.setdefault(b.innings, []).append(b)

    for inn_no in sorted(by_inn):
        rows = by_inn[inn_no]
        first_idx = next(i for i, x in enumerate(balls) if x.seq == rows[0].seq)
        prev_ball = (
            balls[first_idx - 1]
            if first_idx > 0 and balls[first_idx - 1].innings == inn_no
            else None
        )
        start_runs = prev_ball.score_runs if prev_ball else 0
        start_wkts = prev_ball.score_wickets if prev_ball else 0
        last_b = rows[-1]
        t_name = state.setup.team(state.innings[inn_no - 1].batting_team_id).name
        blocks.append(
            {
                "innings": inn_no,
                "team": t_name,
                "fromScore": f"{start_runs}/{start_wkts}",
                "toScore": f"{last_b.score_runs}/{last_b.score_wickets}",
                "runsAdded": sum(r.total_runs for r in rows),
                "wicketsLost": sum(1 for r in rows if r.wicket_kind is not None),
                "legalBalls": sum(1 for r in rows if r.is_legal),
                "fours": sum(1 for r in rows if r.boundary == 4),
                "sixes": sum(1 for r in rows if r.boundary == 6),
                "fromSeq": rows[0].seq,
                "toSeq": last_b.seq,
                "fromLabel": rows[0].label,
                "toLabel": last_b.label,
            }
        )

    seq_set = {b.seq for b in selected}
    hl = [
        h.to_dict()
        for h in detect_highlights(state, balls, limit=40)
        if h.seq in seq_set and h.importance in ("high", "medium")
    ][-8:]

    last_blk = blocks[-1]
    w_cnt = last_blk["wicketsLost"]
    r_cnt = last_blk["runsAdded"]
    b_cnt = last_blk["fours"] + last_blk["sixes"]
    if language == "hi":
        narrative = (
            f"{last_blk['team']} {last_blk['fromScore']} से {last_blk['toScore']} पर पहुँची। "
            f"{r_cnt} रन बने, {w_cnt} विकेट गिरे और {b_cnt} बाउंड्री लगीं।"
        )
    elif language == "hinglish":
        narrative = (
            f"{last_blk['team']} {last_blk['fromScore']} se {last_blk['toScore']} par pahunchi. "
            f"{r_cnt} runs bane, {w_cnt} wicket gire aur {b_cnt} boundaries lagi."
        )
    else:
        r_u = "run" if r_cnt == 1 else "runs"
        w_u = "wicket" if w_cnt == 1 else "wickets"
        b_u = "boundary" if b_cnt == 1 else "boundaries"
        narrative = (
            f"{last_blk['team']} moved from {last_blk['fromScore']} to {last_blk['toScore']}, "
            f"adding {r_cnt} {r_u}, losing {w_cnt} {w_u} and hitting {b_cnt} {b_u}."
        )

    return {
        "cycle": cycle,
        "cycleChanged": False,
        "previousCycle": None,
        "previousResult": None,
        "rangeLabel": range_label,
        "deliveries": len(selected),
        "blocks": blocks,
        "highlights": hl,
        "narrative": narrative,
        "language": language,
        "source": "deterministic",
        "asOfSeq": selected[-1].seq,
    }


def _cycle_change_text(
    cycle: int,
    bat_team: str,
    inn: InningsState,
    prev_result: dict[str, Any] | None,
    language: Language,
) -> str:
    prev_line = ""
    if prev_result and isinstance(prev_result.get("result"), dict):
        rt = prev_result["result"].get("text")
        if rt:
            prev_line = f"{rt}. "
    ov = overs_display(inn.legal_balls)
    if language == "hi":
        return (
            f"{prev_line}अब नया मैच (मैच {cycle}) जारी है: {bat_team} {inn.runs}/{inn.wickets} ({ov})।"
        )
    if language == "hinglish":
        return (
            f"{prev_line}Ab naya match (Match {cycle}) chal raha hai: "
            f"{bat_team} {inn.runs}/{inn.wickets} ({ov})."
        )
    return (
        f"{prev_line}A new match (Match {cycle}) is underway: "
        f"{bat_team} are {inn.runs}/{inn.wickets} ({ov})."
    )
