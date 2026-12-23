"""A chase ends the moment the target is reached; nothing later in the same ball may count."""

import pytest

from krikbuzz.domain.cricket.deliveries import (
    BatterEnd,
    EndReason,
    Wicket,
    chronology_problems,
    truncate_at_win,
)
from krikbuzz.domain.cricket.deliveries import DeliveryOutcome as O
from krikbuzz.domain.cricket.deliveries import DismissalKind as K
from krikbuzz.domain.cricket.errors import InvalidDelivery
from krikbuzz.domain.cricket.state import MatchState, MatchStatus, ResultType
from tests.cricket.helpers import bowled, finish_first_innings, inn, make_match, play, step

KEEPER = "mon-05"  # the fielding side in the second innings is the Monsoons

STUMPED = Wicket(K.STUMPED, fielder_id=KEEPER)


def run_out(end: BatterEnd = BatterEnd.STRIKER) -> Wicket:
    return Wicket(K.RUN_OUT, end, "mon-03")


def chase(need: int) -> MatchState:
    """Second innings with exactly `need` runs still required (the first innings scored need-1)."""
    return finish_first_innings(make_match(), *[O.hit(1)] * (need - 1))


def won(state: MatchState) -> bool:
    return state.status is MatchStatus.COMPLETED


# --- a winning wide comes before a possible stumping ---------------------------------------


def test_winning_wide_ends_the_match_and_a_stumping_after_it_cannot_count() -> None:
    s = chase(1)
    with pytest.raises(InvalidDelivery, match="dismissal after the winning run"):
        step(s, O.wide().with_wicket(STUMPED))
    assert inn(s).wickets == 0  # nothing was applied
    assert won(step(s, O.wide()).state)


def test_stumping_off_a_wide_counts_when_the_wide_does_not_win() -> None:
    s = step(chase(2), O.wide().with_wicket(STUMPED)).state
    assert (inn(s).runs, inn(s).wickets, s.status) == (1, 1, MatchStatus.LIVE)


# --- a winning no-ball penalty --------------------------------------------------------------


def test_no_ball_penalty_alone_can_win() -> None:
    s = step(chase(1), O.no_ball()).state
    assert won(s) and s.innings[1].ended is EndReason.TARGET_REACHED


@pytest.mark.parametrize(
    "outcome",
    [
        O.no_ball().with_wicket(run_out()),
        O.no_ball(1),  # the penalty already won; the run came after
        O.no_ball(4),  # so did the boundary
    ],
)
def test_nothing_after_a_winning_no_ball_penalty_may_count(outcome: O) -> None:
    with pytest.raises(InvalidDelivery):
        step(chase(1), outcome)


def test_no_ball_runs_count_when_the_penalty_alone_is_not_enough() -> None:
    assert inn(step(chase(2), O.no_ball(1)).state).runs == 2
    s = step(chase(2), O.no_ball(4)).state  # penalty 1, then a four: needs the four
    assert won(s) and inn(s).runs == 5 and inn(s).batter_line("fal-01").fours == 1
    survives = step(chase(2), O.no_ball().with_wicket(run_out())).state  # penalty 1 < 2
    assert (inn(survives).runs, inn(survives).wickets, survives.status) == (1, 1, MatchStatus.LIVE)


# --- completed runs and a run-out of a further attempt ------------------------------------


@pytest.mark.parametrize(
    ("need", "outcome"),
    [
        (1, O.hit(1).with_wicket(run_out())),  # winning run completed, then run out going again
        (1, O.hit(1).with_wicket(run_out(BatterEnd.NON_STRIKER))),
        (1, O.hit(2)),  # the second run would come after the match was won
        (2, O.hit(3)),
        (1, O.bye(2)),
        (1, O.leg_bye(3)),
        (1, O.wide(2)),
        (2, O.wide(2)),
    ],
)
def test_runs_and_dismissals_after_the_winning_run_are_rejected(need: int, outcome: O) -> None:
    with pytest.raises(InvalidDelivery, match="cannot count"):
        step(chase(need), outcome)


def test_the_exact_number_of_runs_needed_is_accepted() -> None:
    for need, outcome in [
        (2, O.hit(2)),
        (3, O.hit(3)),
        (2, O.bye(2)),
        (3, O.wide(2)),
        (2, O.leg_bye(2)),
    ]:
        assert won(step(chase(need), outcome).state)


def test_a_run_out_after_a_completed_run_counts_when_that_run_did_not_win() -> None:
    s = step(chase(2), O.hit(1).with_wicket(run_out(BatterEnd.NON_STRIKER))).state
    assert (inn(s).runs, inn(s).wickets, s.status) == (1, 1, MatchStatus.LIVE)
    assert inn(s).batter_line("fal-01").runs == 1


def test_a_run_out_before_the_winning_run_is_completed_counts() -> None:
    for end in BatterEnd:
        s = step(chase(1), O.hit(0).with_wicket(run_out(end))).state
        assert (inn(s).runs, inn(s).wickets, s.status) == (0, 1, MatchStatus.LIVE)


# --- a winning boundary receives its full allowance -----------------------------------------


@pytest.mark.parametrize(
    ("need", "outcome", "scored"),
    [
        (1, O.hit(4), 4),
        (1, O.hit(6), 6),
        (5, O.hit(6), 6),
        (1, O.wide_boundary(), 5),
        (1, O.bye(4), 4),
        (1, O.leg_bye(4), 4),
        (2, O.no_ball(6), 7),  # penalty, then the six
    ],
)
def test_winning_boundaries_are_credited_in_full(need: int, outcome: O, scored: int) -> None:
    s = step(chase(need), outcome).state
    assert won(s) and inn(s).runs == scored
    assert s.result is not None and s.result.type is ResultType.WIN_BY_WICKETS


# --- a wicket that ends the innings before the target is reached -------------------------


def test_the_tenth_wicket_before_the_target_ends_the_chase_as_a_loss() -> None:
    s = finish_first_innings(make_match(), *[O.hit(6)] * 5)  # 30, target 31
    s = play(s, *[bowled()] * 9)
    result = step(s, O.hit(1).with_wicket(run_out(BatterEnd.NON_STRIKER)))
    assert result.state.innings[1].ended is EndReason.ALL_OUT
    final = result.state.result
    assert final is not None
    assert (final.type, final.winner_id, final.margin) == (ResultType.WIN_BY_RUNS, "mon", 29)
    assert inn(result.state).runs == 1  # the completed run counts; the dismissal came after it


# --- pure helpers ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("outcome", "need", "expected"),
    [
        (O.hit(3), 2, O.hit(2)),
        (O.hit(1).with_wicket(run_out()), 1, O.hit(1)),
        (O.wide(2), 1, O.wide(0)),
        (O.wide(2), 2, O.wide(1)),
        (O.wide().with_wicket(STUMPED), 1, O.wide()),
        (O.no_ball(4), 1, O.no_ball(0)),
        (O.no_ball(1).with_wicket(run_out()), 1, O.no_ball(0)),
        (O.bye(3), 2, O.bye(2)),
        (O.no_ball(4), 3, O.no_ball(4)),
        (O.hit(6), 1, O.hit(6)),
        (O.wide_boundary(), 1, O.wide_boundary()),
        (O.dot(), 5, O.dot()),
        (O.hit(2), None, O.hit(2)),
    ],
)
def test_truncate_at_win_keeps_only_what_happened_before_the_win(
    outcome: O, need: int | None, expected: O
) -> None:
    assert truncate_at_win(outcome, need) == expected
    assert chronology_problems(truncate_at_win(outcome, need), need) == []


def test_an_innings_without_a_target_has_no_chronology_limit() -> None:
    assert chronology_problems(O.hit(1).with_wicket(run_out()), None) == []
