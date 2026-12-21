"""Innings, chase and match transitions, events, replay and recovery."""

import json
from dataclasses import replace

import pytest

from krikbuzz.domain.cricket.deliveries import (
    BatterEnd,
    DismissalKind,
    EndReason,
    Wicket,
)
from krikbuzz.domain.cricket.deliveries import DeliveryOutcome as O
from krikbuzz.domain.cricket.engine import (
    apply_delivery,
    replay,
    start_match,
    start_next_match,
)
from krikbuzz.domain.cricket.errors import IllegalState, InvalidDelivery, InvalidTeam
from krikbuzz.domain.cricket.events import (
    DeliveryApplied,
    InningsCompleted,
    MatchCompleted,
    NewMatchInitialized,
    OverCompleted,
    WicketFallen,
)
from krikbuzz.domain.cricket.generation import make_setup, next_setup, simulate_match, simulate_step
from krikbuzz.domain.cricket.models import MatchSetup, TossDecision
from krikbuzz.domain.cricket.state import BatterStatus, MatchState, MatchStatus, ResultType
from krikbuzz.domain.cricket.stats import overs_display, result_text
from krikbuzz.domain.cricket.teams import default_teams
from tests.cricket.helpers import (
    DOT,
    bowled,
    finish_first_innings,
    finish_innings,
    inn,
    make_match,
    play,
    step,
)


def kinds(result) -> list[type]:  # type: ignore[no-untyped-def]
    return [type(e) for e in result.events]


# --- innings ------------------------------------------------------------------


def test_ten_wickets_end_the_innings_with_a_partial_final_over() -> None:
    s = make_match()
    for _ in range(9):
        s = step(s, bowled()).state
    result = step(s, bowled())
    first = result.state.innings[0]
    assert first.ended is EndReason.ALL_OUT and first.wickets == 10
    assert sum(b.status is BatterStatus.OUT for b in first.batters) == 10
    assert sum(b.status is BatterStatus.NOT_OUT for b in first.batters) == 1
    assert (first.overs[-1].complete, first.overs[-1].legal_balls) == (False, 4)
    assert overs_display(first.legal_balls) == "1.4"
    assert kinds(result) == [DeliveryApplied, WicketFallen, OverCompleted, InningsCompleted]
    assert isinstance(result.events[-1], InningsCompleted) and result.events[-1].target == 1


def test_twenty_overs_end_the_innings() -> None:
    s = play(make_match(), *[DOT] * 119)
    result = step(s, DOT)
    first = result.state.innings[0]
    assert first.ended is EndReason.OVERS_COMPLETE and first.legal_balls == 120
    assert overs_display(first.legal_balls) == "20.0"
    assert kinds(result) == [DeliveryApplied, OverCompleted, InningsCompleted]
    assert all(o.complete for o in first.overs) and len(first.overs) == 20
    assert max(b.legal_balls for b in first.bowlers) <= 24


def test_innings_transition_and_target() -> None:
    s = finish_first_innings(make_match(), O.hit(4), O.hit(6), O.hit(2))  # 12 runs
    assert len(s.innings) == 2 and s.status is MatchStatus.LIVE
    first, second = s.innings
    assert (first.runs, second.target) == (12, 13)
    assert (second.batting_team_id, second.bowling_team_id) == ("fal", "mon")
    assert (second.striker_id, second.non_striker_id) == ("fal-01", "fal-02")
    assert (second.runs, second.legal_balls, second.wickets) == (0, 0, 0)
    assert s.needs_bowler


def test_completed_innings_stays_unchanged_once_the_next_one_starts() -> None:
    s = finish_first_innings(make_match(), *[O.hit(6)] * 5)  # 30 runs, target 31
    first_innings = s.innings[0]
    snapshot = s.to_dict()["innings"][0]
    s = play(s, O.hit(6), O.hit(1), bowled())
    assert s.innings[0] == first_innings
    assert s.to_dict()["innings"][0] == snapshot


def test_no_deliveries_after_an_innings_or_match_ends() -> None:
    s = finish_first_innings(make_match())
    first_only = replace(s, innings=(s.innings[0],))
    with pytest.raises(IllegalState, match="innings is complete"):
        apply_delivery(first_only, DOT)
    done = finish_innings(finish_first_innings(make_match()))
    assert done.status is MatchStatus.COMPLETED
    with pytest.raises(IllegalState, match="match is complete"):
        apply_delivery(done, DOT)


# --- chases and results -------------------------------------------------------


def test_successful_chase_ends_the_match_immediately() -> None:
    s = finish_first_innings(make_match(), O.hit(3))  # target 4
    s = play(s, O.hit(2), O.hit(1))
    assert s.status is MatchStatus.LIVE
    result = step(s, O.hit(1))  # 4
    assert result.state.status is MatchStatus.COMPLETED
    assert result.state.innings[1].ended is EndReason.TARGET_REACHED
    # The chase ended part-way through the over, so the shortened over is still reported.
    assert kinds(result) == [DeliveryApplied, OverCompleted, InningsCompleted, MatchCompleted]
    over = result.events[1]
    assert isinstance(over, OverCompleted) and not over.complete and over.legal_balls == 3
    final = result.state.result
    assert final is not None and (final.type, final.winner_id, final.margin) == (
        ResultType.WIN_BY_WICKETS,
        "fal",
        10,
    )
    assert final.balls_remaining == 117
    assert result_text(result.state) == "Outback Falcons won by 10 wickets (117 balls remaining)"


def test_a_winning_wide_ends_the_chase() -> None:
    s = finish_first_innings(make_match(), O.hit(1))  # target 2
    s = play(s, O.wide())
    assert s.status is MatchStatus.LIVE and inn(s).runs == 1
    result = step(s, O.wide())
    assert result.state.status is MatchStatus.COMPLETED
    assert (inn(result.state).runs, inn(result.state).legal_balls) == (2, 0)
    assert result.state.result is not None and result.state.result.balls_remaining == 120


def test_a_winning_no_ball_penalty_ends_the_chase() -> None:
    s = finish_first_innings(make_match())  # all out for 0, target 1
    result = step(s, O.no_ball())
    assert result.state.innings[1].ended is EndReason.TARGET_REACHED
    assert result.state.status is MatchStatus.COMPLETED
    assert not result.state.innings[1].free_hit_next  # nothing is carried past the end


def test_a_winning_boundary() -> None:
    s = finish_first_innings(make_match(), O.hit(3))  # target 4
    result = step(s, O.hit(4))
    assert result.state.status is MatchStatus.COMPLETED
    assert inn(result.state).batter_line("fal-01").fours == 1


def test_victory_by_runs() -> None:
    s = finish_first_innings(make_match(), O.hit(4), O.hit(4), O.hit(2))  # 10, target 11
    s = finish_innings(play(s, O.hit(4), O.hit(1)))  # chase stops on 5
    final = s.result
    assert final is not None
    assert (final.type, final.winner_id, final.margin, final.balls_remaining) == (
        ResultType.WIN_BY_RUNS,
        "mon",
        5,
        None,
    )
    assert result_text(s) == "Indus Monsoons won by 5 runs"


def test_victory_by_wickets() -> None:
    s = finish_first_innings(make_match(), O.hit(6))  # target 7
    s = play(s, bowled(), bowled(), bowled(), O.hit(6))
    result = step(s, O.hit(1))
    final = result.state.result
    assert final is not None
    assert (final.type, final.winner_id, final.margin, final.balls_remaining) == (
        ResultType.WIN_BY_WICKETS,
        "fal",
        7,
        115,
    )
    assert result_text(result.state) == "Outback Falcons won by 7 wickets (115 balls remaining)"


def test_tied_match() -> None:
    s = finish_first_innings(make_match(), O.hit(6))  # target 7
    s = finish_innings(play(s, O.hit(6)))
    final = s.result
    assert final is not None and final.type is ResultType.TIE and final.winner_id is None
    assert s.innings[1].runs == 6 and result_text(s) == "Match tied"


def test_required_runs_never_display_below_zero() -> None:
    from krikbuzz.domain.cricket.stats import team_stats

    s = finish_first_innings(make_match(), O.hit(1))  # target 2
    s = play(s, O.wide_boundary())  # 5 runs: chase over
    stats = team_stats(inn(s))
    assert stats.runs_required == 0 and stats.required_run_rate == 0.0


# --- events: a final ball can complete an over, an innings and a match --------


def test_final_delivery_completing_over_and_innings_keeps_both_events() -> None:
    s = make_match()
    s = play(
        s, *[bowled()] * 5, bowled(), *[bowled()] * 3, DOT, DOT
    )  # 9 wickets, 2 dots (over 2: 5 balls)
    result = step(s, bowled())  # 10th wicket on the 6th legal ball of over 2
    assert kinds(result) == [DeliveryApplied, WicketFallen, OverCompleted, InningsCompleted]
    over = result.events[2]
    assert isinstance(over, OverCompleted) and over.complete and over.legal_balls == 6
    assert result.state.innings[0].ended is EndReason.ALL_OUT


def test_chase_won_on_the_last_ball_of_an_over() -> None:
    s = finish_first_innings(make_match(), O.hit(1))  # target 2
    s = play(s, *[DOT] * 5)
    result = step(s, O.hit(2))
    assert kinds(result) == [DeliveryApplied, OverCompleted, InningsCompleted, MatchCompleted]
    over = result.events[1]
    assert isinstance(over, OverCompleted) and over.complete and over.runs == 2


def test_run_out_on_the_winning_ball_still_wins_the_match() -> None:
    s = finish_first_innings(make_match(), O.hit(2))  # target 3
    s = play(s, O.hit(1))
    # The second run was completed before the dismissal, so the target counts as reached
    # even though a wicket also falls.
    winning = O.hit(1).with_wicket(Wicket(DismissalKind.RUN_OUT, BatterEnd.NON_STRIKER, "mon-03"))
    s = play(s, O.hit(1))
    assert s.status is MatchStatus.LIVE  # 2 runs, target 3
    result = step(s, winning)
    assert result.state.innings[1].ended is EndReason.TARGET_REACHED
    assert kinds(result)[:2] == [DeliveryApplied, WicketFallen]


# --- new match cycle ----------------------------------------------------------


def test_next_match_cycle_starts_clean_and_leaves_the_old_match_inspectable() -> None:
    first = finish_innings(finish_first_innings(make_match(first="mon", cycle=1)))
    snapshot = first.to_dict()
    setup = next_setup(first.setup, root_seed=99)
    started = start_next_match(first, setup)
    fresh = started.state
    assert (fresh.cycle_no, fresh.status, fresh.delivery_count) == (2, MatchStatus.LIVE, 0)
    assert len(fresh.innings) == 1 and fresh.innings[0].runs == 0 and fresh.result is None
    assert isinstance(started.events[0], NewMatchInitialized) and started.events[0].cycle_no == 2
    assert first.to_dict() == snapshot  # the finished match is untouched
    assert first.result is not None and result_text(first) is not None


def test_next_match_requires_a_finished_match_and_the_next_cycle_number() -> None:
    live = make_match()
    with pytest.raises(IllegalState, match="not complete"):
        start_next_match(live, make_setup(2, 5))
    done = finish_innings(finish_first_innings(make_match(cycle=7)))
    with pytest.raises(IllegalState, match="expected cycle 8"):
        start_next_match(done, make_setup(3, 5))


def test_starting_a_match_validates_the_setup() -> None:
    a, b = default_teams()
    with pytest.raises(InvalidTeam, match="toss winner"):
        start_match(MatchSetup(1, a, b, "nobody", TossDecision.BAT, 1))


# --- replay and recovery ------------------------------------------------------


def all_deliveries(state: MatchState):  # type: ignore[no-untyped-def]
    return [d for i in state.innings for d in i.deliveries]


def test_replaying_recorded_deliveries_reproduces_the_scorecard() -> None:
    final = simulate_match(start_match(make_setup(1, 2026)).state)
    rebuilt = replay(final.setup, all_deliveries(final))
    assert rebuilt.to_dict() == final.to_dict()


def test_replay_detects_a_tampered_record() -> None:
    final = simulate_match(start_match(make_setup(1, 2026)).state)
    records = all_deliveries(final)
    records[10] = replace(records[10], runs_after=records[10].runs_after + 1)
    with pytest.raises(IllegalState, match="does not reproduce"):
        replay(final.setup, records)


def test_state_survives_serialization_and_continues_identically() -> None:
    state = start_match(make_setup(1, 77)).state
    for _ in range(150):  # well into the first innings, or just past it
        state = simulate_step(state).state
    restored = MatchState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert restored == state
    a, b = state, restored
    while a.status is MatchStatus.LIVE:
        a, b = simulate_step(a).state, simulate_step(b).state
    assert a.to_dict() == b.to_dict()


def test_completed_match_round_trips_with_result() -> None:
    final = simulate_match(start_match(make_setup(3, 5)).state)
    restored = MatchState.from_dict(json.loads(json.dumps(final.to_dict())))
    assert restored == final and restored.result == final.result


def test_unknown_schema_versions_are_rejected() -> None:
    data = start_match(make_setup(1, 1)).state.to_dict()
    data["schema_version"] = 99
    with pytest.raises(IllegalState, match="schema version"):
        MatchState.from_dict(data)


def test_applying_an_invalid_outcome_leaves_the_state_unchanged() -> None:
    s = play(make_match(), O.hit(1))
    before = s.to_dict()
    with pytest.raises(InvalidDelivery):
        apply_delivery(s, O.no_ball().with_wicket(Wicket(DismissalKind.BOWLED)))
    assert s.to_dict() == before
