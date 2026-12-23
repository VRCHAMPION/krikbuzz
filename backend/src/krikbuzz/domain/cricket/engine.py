"""State transitions: start a match, assign a bowler, apply a delivery, replay a history.

Nothing in this module is random. Given the same state and the same outcome the result is
always identical, so recorded deliveries can be replayed to rebuild a match exactly.
"""

from collections.abc import Iterable
from dataclasses import replace

from krikbuzz.domain.cricket.bowling import bowler_problem
from krikbuzz.domain.cricket.deliveries import (
    BatterEnd,
    Delivery,
    DeliveryOutcome,
    DismissalKind,
    EndReason,
    Extra,
    Wicket,
    chronology_problems,
    validate_outcome,
)
from krikbuzz.domain.cricket.errors import IllegalState, InvalidDelivery
from krikbuzz.domain.cricket.events import (
    DeliveryApplied,
    Event,
    InningsCompleted,
    MatchCompleted,
    NewMatchInitialized,
    OverCompleted,
    StepResult,
    WicketFallen,
)
from krikbuzz.domain.cricket.invariants import check_invariants
from krikbuzz.domain.cricket.models import MatchSetup, Team
from krikbuzz.domain.cricket.state import (
    LEGAL_BALLS_PER_OVER,
    MAX_LEGAL_BALLS,
    MAX_WICKETS,
    BatterLine,
    BatterStatus,
    BowlerLine,
    Dismissal,
    Extras,
    FallOfWicket,
    InningsState,
    MatchResult,
    MatchState,
    MatchStatus,
    OverSummary,
    Partnership,
    ResultType,
)
from krikbuzz.domain.cricket.teams import validate_setup


def _new_innings(
    setup: MatchSetup, number: int, batting: Team, bowling: Team, target: int | None
) -> InningsState:
    order = batting.batting_order
    batters = tuple(
        BatterLine(pid, status=BatterStatus.AT_CREASE if i < 2 else BatterStatus.YET_TO_BAT)
        for i, pid in enumerate(order)
    )
    return InningsState(
        number=number,
        batting_team_id=batting.id,
        bowling_team_id=bowling.id,
        batting_order=order,
        batters=batters,
        bowlers=(),
        striker_id=order[0],
        non_striker_id=order[1],
        current_bowler_id=None,
        last_over_bowler_id=None,
        next_batter_index=2,
        runs=0,
        wickets=0,
        legal_balls=0,
        attempts=0,
        extras=Extras(),
        over_no=1,
        over_attempts=0,
        over_legal=0,
        over_runs=0,
        over_bowler_runs=0,
        over_wickets=0,
        free_hit_next=False,
        partnership=Partnership((order[0], order[1])),
        fall_of_wickets=(),
        overs=(),
        deliveries=(),
        target=target,
    )


def start_match(setup: MatchSetup) -> StepResult:
    """Validate the setup and open the first innings. A bowler must be assigned before play."""
    validate_setup(setup)
    first = _new_innings(setup, 1, setup.batting_first, setup.bowling_first, None)
    state = MatchState(setup, (first,), MatchStatus.LIVE, None, 0)
    event = NewMatchInitialized(
        cycle_no=setup.cycle_no,
        team_ids=(setup.team_a.id, setup.team_b.id),
        toss_winner_id=setup.toss_winner_id,
        toss_decision=setup.toss_decision,
        batting_first_id=setup.batting_first.id,
    )
    return StepResult(state, (event,))


def start_next_match(previous: MatchState, setup: MatchSetup) -> StepResult:
    """Begin the next match cycle. The previous state is untouched and stays inspectable."""
    if previous.status is not MatchStatus.COMPLETED:
        raise IllegalState("the current match is not complete")
    if setup.cycle_no != previous.cycle_no + 1:
        raise IllegalState(f"expected cycle {previous.cycle_no + 1}, got cycle {setup.cycle_no}")
    return start_match(setup)


def _live_innings(state: MatchState) -> InningsState:
    if state.status is MatchStatus.COMPLETED:
        raise IllegalState("the match is complete")
    inn = state.current_innings
    if inn.ended is not None:
        raise IllegalState("the innings is complete")
    return inn


def assign_bowler(state: MatchState, bowler_id: str) -> MatchState:
    """Choose who bowls the next over (rules: see ``bowling.bowler_problem``)."""
    inn = _live_innings(state)
    if inn.current_bowler_id is not None:
        raise IllegalState("an over is in progress; the bowler cannot be changed")
    problem = bowler_problem(state, bowler_id)
    if problem is not None:
        name = state.setup.player(bowler_id).name if _known(state, bowler_id) else bowler_id
        raise InvalidDelivery(f"{name} {problem}")
    bowlers = inn.bowlers
    if inn.bowler_line(bowler_id) is None:
        bowlers = (*bowlers, BowlerLine(bowler_id))
    updated = replace(inn, bowlers=bowlers, current_bowler_id=bowler_id)
    return replace(state, innings=(*state.innings[:-1], updated))


def _known(state: MatchState, player_id: str) -> bool:
    return any(t.has_player(player_id) for t in (state.setup.team_a, state.setup.team_b))


def _check_wicket_people(wicket: Wicket, fielding: Team) -> None:
    fielder = wicket.fielder_id
    kind = wicket.kind
    if kind in (DismissalKind.BOWLED, DismissalKind.LBW):
        if fielder is not None:
            raise InvalidDelivery(f"{kind.value} has no fielder")
    elif kind is DismissalKind.STUMPED:
        if fielder != fielding.keeper_id:
            raise InvalidDelivery("a stumping must be credited to the wicketkeeper")
    elif fielder is None or not fielding.has_player(fielder):
        raise InvalidDelivery(f"{kind.value} needs a fielder from the fielding team")


def _end_reason(inn: InningsState, runs: int, wickets: int, legal_balls: int) -> EndReason | None:
    # Target is checked first: a chase that reaches the target is won even if that ball
    # also costs the last wicket (the runs were completed before the run-out).
    if inn.target is not None and runs >= inn.target:
        return EndReason.TARGET_REACHED
    if wickets == MAX_WICKETS:
        return EndReason.ALL_OUT
    if legal_balls == MAX_LEGAL_BALLS:
        return EndReason.OVERS_COMPLETE
    return None


def _result(first: InningsState, second: InningsState) -> MatchResult:
    assert second.target is not None
    if second.runs >= second.target:
        return MatchResult(
            ResultType.WIN_BY_WICKETS,
            second.batting_team_id,
            MAX_WICKETS - second.wickets,
            MAX_LEGAL_BALLS - second.legal_balls,
        )
    if second.runs == second.target - 1:
        return MatchResult(ResultType.TIE, None, None, None)
    return MatchResult(
        ResultType.WIN_BY_RUNS, first.batting_team_id, second.target - 1 - second.runs, None
    )


def apply_delivery(state: MatchState, outcome: DeliveryOutcome) -> StepResult:
    """Apply one ball to the match. Raises if the outcome or the state does not allow it."""
    inn = _live_innings(state)
    bowler_id = inn.current_bowler_id
    if bowler_id is None:
        raise IllegalState("assign a bowler before applying a delivery")
    striker_id, non_striker_id = inn.striker_id, inn.non_striker_id
    assert striker_id is not None and non_striker_id is not None

    setup = state.setup
    validate_outcome(outcome, free_hit=inn.free_hit_next)
    runs_needed = None if inn.target is None else inn.target - inn.runs
    late = chronology_problems(outcome, runs_needed)
    if late:
        raise InvalidDelivery("; ".join(late))
    wicket = outcome.wicket
    if wicket is not None:
        _check_wicket_people(wicket, setup.team(inn.bowling_team_id))

    legal = outcome.is_legal
    total = outcome.total_runs
    order = inn.batting_order
    batters = list(inn.batters)

    # --- batting figures -----------------------------------------------------------------
    si = order.index(striker_id)
    line = batters[si]
    batters[si] = replace(
        line,
        balls=line.balls + int(outcome.faced_by_striker),
        runs=line.runs + outcome.bat_runs,
        fours=line.fours + int(outcome.is_bat_boundary and outcome.boundary == 4),
        sixes=line.sixes + int(outcome.is_bat_boundary and outcome.boundary == 6),
    )
    dismissed_id: str | None = None
    if wicket is not None:
        dismissed_id = striker_id if wicket.dismissed is BatterEnd.STRIKER else non_striker_id
        di = order.index(dismissed_id)
        credited_bowler = bowler_id if wicket.credited_to_bowler else None
        batters[di] = replace(
            batters[di],
            status=BatterStatus.OUT,
            dismissal=Dismissal(wicket.kind, credited_bowler, wicket.fielder_id),
        )

    # --- bowling figures -----------------------------------------------------------------
    bowlers = list(inn.bowlers)
    bi = next(i for i, b in enumerate(bowlers) if b.player_id == bowler_id)
    bw = bowlers[bi]
    bowlers[bi] = replace(
        bw,
        legal_balls=bw.legal_balls + int(legal),
        runs=bw.runs + outcome.bowler_runs,
        wickets=bw.wickets + int(wicket is not None and wicket.credited_to_bowler),
        wides=bw.wides + int(outcome.extra is Extra.WIDE),
        no_balls=bw.no_balls + int(outcome.extra is Extra.NO_BALL),
        dot_balls=bw.dot_balls + int(legal and total == 0),
    )

    # --- team totals ---------------------------------------------------------------------
    extras = inn.extras
    match outcome.extra:
        case Extra.WIDE:
            extras = replace(extras, wides=extras.wides + outcome.extra_runs)
        case Extra.NO_BALL:
            extras = replace(extras, no_balls=extras.no_balls + outcome.extra_runs)
        case Extra.BYE:
            extras = replace(extras, byes=extras.byes + outcome.extra_runs)
        case Extra.LEG_BYE:
            extras = replace(extras, leg_byes=extras.leg_byes + outcome.extra_runs)
        case _:
            pass
    runs = inn.runs + total
    wickets = inn.wickets + int(wicket is not None)
    legal_balls = inn.legal_balls + int(legal)
    ended = _end_reason(inn, runs, wickets, legal_balls)

    # --- strike, wicket and replacement batter -------------------------------------------
    # Strike changes only on runs physically run, never on boundaries or penalty runs.
    striker: str | None = striker_id
    non_striker: str | None = non_striker_id
    if outcome.physical_runs % 2 == 1:
        striker, non_striker = non_striker, striker
    partnership = Partnership(
        inn.partnership.batter_ids, inn.partnership.runs + total, inn.partnership.balls + int(legal)
    )
    fall_of_wickets = inn.fall_of_wickets
    next_index = inn.next_batter_index
    if dismissed_id is not None:
        fall_of_wickets = (
            *fall_of_wickets,
            FallOfWicket(wickets, runs, legal_balls, dismissed_id, partnership.runs),
        )
        survivor = non_striker if dismissed_id == striker else striker
        newcomer: str | None = None
        if ended is None:  # no replacement is needed once the innings is over
            newcomer = order[next_index]
            ni = next_index
            batters[ni] = replace(batters[ni], status=BatterStatus.AT_CREASE)
            next_index += 1
        # The newcomer takes the end the dismissed batter occupied after any crossing.
        if dismissed_id == striker:
            striker = newcomer
        else:
            non_striker = newcomer
        partnership = Partnership(tuple(p for p in (survivor, newcomer) if p is not None))

    # --- over progress, free hit and innings end -----------------------------------------
    over_attempts = inn.over_attempts + 1
    over_legal = inn.over_legal + int(legal)
    over_runs = inn.over_runs + total
    over_bowler_runs = inn.over_bowler_runs + outcome.bowler_runs
    over_wickets = inn.over_wickets + int(wicket is not None)
    free_hit_next = outcome.extra is Extra.NO_BALL or (inn.free_hit_next and not legal)

    suffix = {Extra.WIDE: " Wd", Extra.NO_BALL: " Nb"}.get(outcome.extra, "")
    label = f"{inn.over_no - 1}.{inn.over_legal + 1}{suffix}"

    overs = inn.overs
    over_done = legal and over_legal == LEGAL_BALLS_PER_OVER
    summary: OverSummary | None = None
    if over_done:
        maiden = over_bowler_runs == 0
        bowlers[bi] = replace(bowlers[bi], maidens=bowlers[bi].maidens + int(maiden))
        summary = OverSummary(
            inn.over_no,
            bowler_id,
            over_runs,
            over_bowler_runs,
            over_wickets,
            over_legal,
            over_attempts,
            maiden,
            True,
        )
    elif ended is not None:
        summary = OverSummary(
            inn.over_no,
            bowler_id,
            over_runs,
            over_bowler_runs,
            over_wickets,
            over_legal,
            over_attempts,
            False,
            False,
        )
    over_no = inn.over_no
    current_bowler: str | None = bowler_id
    last_over_bowler = inn.last_over_bowler_id
    if summary is not None:
        overs = (*overs, summary)
        over_attempts = over_legal = over_runs = over_bowler_runs = over_wickets = 0
    if over_done:
        current_bowler, last_over_bowler = None, bowler_id
        if ended is None:
            over_no += 1
            striker, non_striker = non_striker, striker  # batters change ends after an over

    if ended is not None:
        batters = [
            replace(b, status=BatterStatus.NOT_OUT) if b.status is BatterStatus.AT_CREASE else b
            for b in batters
        ]

    delivery = Delivery(
        innings=inn.number,
        over_no=inn.over_no,
        ball_in_over=inn.over_attempts + 1,
        legal_in_over=inn.over_legal + int(legal),
        legal_in_innings=legal_balls,
        label=label,
        batting_team_id=inn.batting_team_id,
        striker_id=striker_id,
        non_striker_id=non_striker_id,
        bowler_id=bowler_id,
        outcome=outcome,
        is_free_hit=inn.free_hit_next,
        dismissed_id=dismissed_id,
        runs_before=inn.runs,
        wickets_before=inn.wickets,
        runs_after=runs,
        wickets_after=wickets,
        striker_after_id=striker,
        non_striker_after_id=non_striker,
        innings_end=ended,
    )  # fmt: skip

    updated = replace(
        inn,
        batters=tuple(batters),
        bowlers=tuple(bowlers),
        striker_id=striker,
        non_striker_id=non_striker,
        current_bowler_id=current_bowler,
        last_over_bowler_id=last_over_bowler,
        next_batter_index=next_index,
        runs=runs,
        wickets=wickets,
        legal_balls=legal_balls,
        attempts=inn.attempts + 1,
        extras=extras,
        over_no=over_no,
        over_attempts=over_attempts,
        over_legal=over_legal,
        over_runs=over_runs,
        over_bowler_runs=over_bowler_runs,
        over_wickets=over_wickets,
        free_hit_next=free_hit_next and ended is None,
        partnership=partnership,
        fall_of_wickets=fall_of_wickets,
        overs=overs,
        deliveries=(*inn.deliveries, delivery),
        ended=ended,
    )

    # --- events and innings / match transitions ------------------------------------------
    events: list[Event] = [DeliveryApplied(delivery)]
    if wicket is not None and dismissed_id is not None:
        events.append(
            WicketFallen(
                inn.number,
                wickets,
                dismissed_id,
                wicket.kind,
                bowler_id if wicket.credited_to_bowler else None,
                wicket.fielder_id,
                runs,
                legal_balls,
            )
        )
    if summary is not None:
        events.append(
            OverCompleted(
                inn.number,
                summary.over_no,
                bowler_id,
                summary.runs,
                summary.wickets,
                summary.legal_balls,
                summary.maiden,
                summary.complete,
            )
        )

    innings = (*state.innings[:-1], updated)
    status, result = state.status, state.result
    if ended is not None:
        target = runs + 1 if inn.number == 1 else None
        events.append(InningsCompleted(inn.number, ended, runs, wickets, legal_balls, target))
        if inn.number == 1:
            second = _new_innings(
                setup,
                2,
                setup.team(inn.bowling_team_id),
                setup.team(inn.batting_team_id),
                runs + 1,
            )
            innings = (*innings, second)
        else:
            status, result = MatchStatus.COMPLETED, _result(innings[0], updated)
            events.append(MatchCompleted(result))

    new_state = MatchState(setup, innings, status, result, state.delivery_count + 1)
    check_invariants(new_state)
    return StepResult(new_state, tuple(events), delivery)


def replay(setup: MatchSetup, deliveries: Iterable[Delivery]) -> MatchState:
    """Rebuild a match from recorded deliveries, verifying each one reproduces exactly."""
    state = start_match(setup).state
    for recorded in deliveries:
        if state.needs_bowler:
            state = assign_bowler(state, recorded.bowler_id)
        step = apply_delivery(state, recorded.outcome)
        if step.delivery != recorded:
            raise IllegalState(
                f"recorded delivery {recorded.innings}.{recorded.label} does not reproduce"
            )
        state = step.state
    return state
