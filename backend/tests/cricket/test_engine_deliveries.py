"""Ball-by-ball behaviour of the engine, using injected outcomes (no randomness)."""

from dataclasses import replace

import pytest

from krikbuzz.domain.cricket.bowling import legal_bowler_choices
from krikbuzz.domain.cricket.deliveries import (
    BatterEnd,
    DismissalKind,
    Wicket,
)
from krikbuzz.domain.cricket.deliveries import DeliveryOutcome as O
from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler, start_match
from krikbuzz.domain.cricket.errors import IllegalState, InvalidDelivery
from krikbuzz.domain.cricket.events import DeliveryApplied, OverCompleted, WicketFallen
from krikbuzz.domain.cricket.models import MatchSetup, TossDecision
from krikbuzz.domain.cricket.state import BatterStatus
from krikbuzz.domain.cricket.teams import default_teams
from tests.cricket.helpers import (
    DOT,
    bowl_overs,
    bowled,
    caught,
    inn,
    make_match,
    non_bowler,
    play,
    run_out,
    step,
)

K = DismissalKind


def crease(state):  # type: ignore[no-untyped-def]
    i = inn(state)
    return i.striker_id, i.non_striker_id


# --- runs and strike ----------------------------------------------------------


def test_dot_ball() -> None:
    s = step(make_match(), DOT, "fal-06").state
    i = inn(s)
    assert (i.runs, i.legal_balls, i.attempts) == (0, 1, 1)
    assert crease(s) == ("mon-01", "mon-02")
    assert i.batter_line("mon-01").balls == 1
    assert i.bowler_line("fal-06").dot_balls == 1


def test_single_changes_strike() -> None:
    i = inn(play(make_match(), O.hit(1)))
    assert i.runs == 1 and (i.striker_id, i.non_striker_id) == ("mon-02", "mon-01")
    assert i.batter_line("mon-01").runs == 1


def test_two_runs_keep_strike() -> None:
    i = inn(play(make_match(), O.hit(2)))
    assert i.runs == 2 and i.striker_id == "mon-01"


def test_three_runs_change_strike() -> None:
    i = inn(play(make_match(), O.hit(3)))
    assert i.runs == 3 and i.striker_id == "mon-02"


def test_four_and_six_are_boundaries_without_running() -> None:
    four = inn(play(make_match(), O.hit(4)))
    assert (four.runs, four.striker_id) == (4, "mon-01")
    assert four.batter_line("mon-01").fours == 1
    both = inn(play(make_match(), O.hit(4), O.hit(6)))
    line = both.batter_line("mon-01")
    assert (line.runs, line.fours, line.sixes) == (10, 1, 1)


# --- wides and no-balls -------------------------------------------------------


def test_single_wide_without_a_run_does_not_change_strike() -> None:
    i = inn(play(make_match(), O.wide()))
    assert (i.runs, i.legal_balls, i.attempts) == (1, 0, 1)
    assert i.striker_id == "mon-01"
    assert i.batter_line("mon-01").balls == 0  # a wide is not faced
    assert (i.extras.wides, i.bowler_line("fal-06").wides, i.bowler_line("fal-06").runs) == (
        1,
        1,
        1,
    )


def test_wides_with_completed_runs() -> None:
    two = inn(play(make_match(), O.wide(2)))  # 1 penalty + 2 run: team 3, strike unchanged
    assert (two.runs, two.striker_id, two.extras.wides) == (3, "mon-01", 3)
    one = inn(play(make_match(), O.wide(1)))  # 1 penalty + 1 run: strike changes
    assert (one.runs, one.striker_id) == (2, "mon-02")
    boundary = inn(play(make_match(), O.wide_boundary()))
    assert (boundary.runs, boundary.striker_id, boundary.legal_balls) == (5, "mon-01", 0)
    assert boundary.batter_line("mon-01").fours == 0  # not a batter boundary


def test_no_ball_is_illegal_but_faced_and_arms_a_free_hit() -> None:
    i = inn(play(make_match(), O.no_ball()))
    assert (i.runs, i.legal_balls, i.attempts) == (1, 0, 1)
    assert i.batter_line("mon-01").balls == 1
    assert i.free_hit_next
    assert (i.extras.no_balls, i.bowler_line("fal-06").no_balls, i.bowler_line("fal-06").runs) == (
        1,
        1,
        1,
    )


def test_no_ball_with_one_run_adds_two_and_changes_strike() -> None:
    i = inn(play(make_match(), O.no_ball(1)))
    assert i.runs == 2 and i.striker_id == "mon-02"
    assert i.batter_line("mon-01").runs == 1
    assert i.bowler_line("fal-06").runs == 2


def test_no_ball_boundary_counts_for_the_batter() -> None:
    i = inn(play(make_match(), O.no_ball(4)))
    line = i.batter_line("mon-01")
    assert (i.runs, line.runs, line.fours, i.striker_id) == (5, 4, 1, "mon-01")
    assert i.extras.no_balls == 1


# --- byes and leg-byes --------------------------------------------------------


@pytest.mark.parametrize("make", [O.bye, O.leg_bye], ids=["bye", "leg_bye"])
def test_byes_and_leg_byes_are_team_runs_not_batter_or_bowler_runs(make) -> None:  # type: ignore[no-untyped-def]
    i = inn(play(make_match(), make(1)))
    assert (i.runs, i.legal_balls, i.striker_id) == (1, 1, "mon-02")
    assert i.batter_line("mon-01").runs == 0 and i.batter_line("mon-01").balls == 1
    assert i.bowler_line("fal-06").runs == 0
    assert (i.extras.byes + i.extras.leg_byes) == 1


def test_bye_boundary_is_not_a_batter_four() -> None:
    i = inn(play(make_match(), O.bye(4)))
    assert (i.runs, i.striker_id, i.batter_line("mon-01").fours) == (4, "mon-01", 0)


# --- free hits ----------------------------------------------------------------


def test_free_hit_is_armed_by_a_no_ball_and_used_by_the_next_legal_ball() -> None:
    s = play(make_match(), O.no_ball())
    step_result = step(s, O.hit(6))
    assert step_result.delivery is not None and step_result.delivery.is_free_hit
    assert not inn(step_result.state).free_hit_next


def test_free_hit_continues_through_illegal_deliveries() -> None:
    s = play(make_match(), O.no_ball(), O.wide(), O.no_ball(1))
    assert inn(s).free_hit_next
    s = play(s, O.hit(1))  # the first legal ball finally uses it
    assert not inn(s).free_hit_next


def test_free_hit_blocks_ordinary_dismissals_but_allows_run_out() -> None:
    s = play(make_match(), O.no_ball())
    for outcome in (bowled(), caught("fal-03"), O.dot().with_wicket(Wicket(K.LBW))):
        with pytest.raises(InvalidDelivery, match="free hit"):
            step(s, outcome)
    result = step(s, run_out(1, BatterEnd.NON_STRIKER))
    assert inn(result.state).wickets == 1


# --- dismissals ---------------------------------------------------------------


def test_bowled_credits_the_bowler_and_brings_in_the_next_batter() -> None:
    s = play(make_match(), bowled())
    i = inn(s)
    out = i.batter_line("mon-01")
    assert out.status is BatterStatus.OUT and out.dismissal is not None
    assert (out.dismissal.kind, out.dismissal.bowler_id) == (K.BOWLED, "fal-06")
    assert i.bowler_line("fal-06").wickets == 1 and i.wickets == 1
    assert crease(s) == ("mon-03", "mon-02")
    assert i.batter_line("mon-03").status is BatterStatus.AT_CREASE
    assert i.partnership.batter_ids == ("mon-02", "mon-03") and i.partnership.runs == 0
    assert (i.fall_of_wickets[0].wicket_no, i.fall_of_wickets[0].team_runs) == (1, 0)


def test_caught_needs_a_fielder_from_the_fielding_team() -> None:
    s = make_match()
    with pytest.raises(InvalidDelivery, match="fielder"):
        step(s, O.dot().with_wicket(Wicket(K.CAUGHT)))
    with pytest.raises(InvalidDelivery, match="fielder"):
        step(s, caught("mon-05"))  # a batting-team player cannot take the catch
    done = play(s, caught("fal-05"))
    assert inn(done).batter_line("mon-01").dismissal.fielder_id == "fal-05"  # type: ignore[union-attr]
    assert inn(done).bowler_line("fal-06").wickets == 1


def test_lbw_is_credited_to_the_bowler_and_needs_no_fielder() -> None:
    s = play(make_match(), O.dot().with_wicket(Wicket(K.LBW)))
    assert inn(s).bowler_line("fal-06").wickets == 1
    with pytest.raises(InvalidDelivery, match="no fielder"):
        step(make_match(), O.dot().with_wicket(Wicket(K.LBW, fielder_id="fal-05")))


def test_stumping_must_be_by_the_keeper() -> None:
    with pytest.raises(InvalidDelivery, match="wicketkeeper"):
        step(make_match(), O.dot().with_wicket(Wicket(K.STUMPED, fielder_id="fal-03")))
    s = play(make_match(), O.dot().with_wicket(Wicket(K.STUMPED, fielder_id="fal-05")))
    assert inn(s).bowler_line("fal-06").wickets == 1


def test_run_out_is_not_credited_to_the_bowler() -> None:
    s = play(make_match(), run_out())
    i = inn(s)
    assert i.wickets == 1 and i.bowler_line("fal-06").wickets == 0
    assert i.batter_line("mon-01").dismissal.bowler_id is None  # type: ignore[union-attr]


def test_non_striker_run_out_removes_the_non_striker() -> None:
    s = play(make_match(), run_out(0, BatterEnd.NON_STRIKER))
    i = inn(s)
    assert i.batter_line("mon-02").status is BatterStatus.OUT
    assert crease(s) == ("mon-01", "mon-03")  # newcomer takes the vacated end


def test_non_striker_run_out_after_a_completed_run() -> None:
    # One run completed means the batters crossed; the non-striker was running to the
    # striker's end, so the newcomer faces the next ball.
    s = play(make_match(), run_out(1, BatterEnd.NON_STRIKER))
    assert inn(s).batter_line("mon-01").runs == 1
    assert crease(s) == ("mon-03", "mon-01")


def test_dismissed_batter_never_returns() -> None:
    s = play(make_match(), bowled(), bowled())
    assert {inn(s).striker_id, inn(s).non_striker_id}.isdisjoint({"mon-01"})
    assert inn(s).batter_line("mon-01").status is BatterStatus.OUT


# --- overs --------------------------------------------------------------------


def test_sixth_legal_ball_completes_the_over() -> None:
    s = play(make_match(), *[DOT] * 5)
    result = step(s, DOT)
    i = inn(result.state)
    assert (i.over_no, i.legal_balls, i.current_bowler_id, i.last_over_bowler_id) == (
        2,
        6,
        None,
        "fal-06",
    )
    assert crease(result.state) == ("mon-02", "mon-01")  # batters change ends
    assert i.overs[0].maiden and i.bowler_line("fal-06").maidens == 1
    assert [type(e) for e in result.events] == [DeliveryApplied, OverCompleted]
    assert result.state.needs_bowler


def test_single_on_the_last_ball_leaves_the_same_batter_on_strike() -> None:
    s = play(make_match(), *[DOT] * 5, O.hit(1))
    assert crease(s) == ("mon-01", "mon-02")  # swapped by the run, swapped back at the over's end


def test_wicket_on_the_last_ball_puts_the_newcomer_at_the_non_strikers_end() -> None:
    s = play(make_match(), *[DOT] * 5, bowled())
    assert crease(s) == ("mon-02", "mon-03")


def test_over_with_more_than_six_attempts() -> None:
    s = play(make_match(), O.wide(), O.wide(), *[DOT] * 6)
    i = inn(s)
    assert (i.legal_balls, i.attempts, i.over_no) == (6, 8, 2)
    over = i.overs[0]
    assert (over.runs, over.attempts, over.legal_balls, over.maiden) == (2, 8, 6, False)
    labels = [d.label for d in i.deliveries]
    assert labels == ["0.1 Wd", "0.1 Wd", "0.1", "0.2", "0.3", "0.4", "0.5", "0.6"]
    assert [d.ball_in_over for d in i.deliveries] == list(range(1, 9))


def test_over_runs_include_every_kind_of_run() -> None:
    s = play(make_match(), O.wide(), O.no_ball(1), O.bye(2), O.hit(4), O.hit(6), DOT, DOT, DOT)
    over = inn(s).overs[0]
    assert over.runs == 1 + 2 + 2 + 4 + 6
    assert over.bowler_runs == 1 + 2 + 0 + 4 + 6  # byes are not charged to the bowler


# --- bowling rules ------------------------------------------------------------


def test_the_same_bowler_cannot_bowl_consecutive_overs() -> None:
    s = bowl_overs(make_match(), ["fal-06"])
    with pytest.raises(InvalidDelivery, match="previous over"):
        assign_bowler(s, "fal-06")
    assert "fal-06" not in legal_bowler_choices(s)


def test_a_bowler_is_limited_to_four_overs() -> None:
    s = bowl_overs(make_match(), ["fal-09", "fal-10"] * 4)
    with pytest.raises(InvalidDelivery, match="already bowled 4 overs"):
        assign_bowler(s, "fal-09")
    assert inn(s).bowler_line("fal-09").legal_balls == 24


def test_only_eligible_players_may_bowl() -> None:
    s = make_match()
    with pytest.raises(InvalidDelivery, match="not a bowler"):
        assign_bowler(s, "fal-05")  # the wicketkeeper
    with pytest.raises(InvalidDelivery, match="not a member"):
        assign_bowler(s, "mon-09")  # the batting side


def test_a_bowler_cannot_be_changed_mid_over_and_must_exist_before_a_ball() -> None:
    s = assign_bowler(make_match(), "fal-06")
    with pytest.raises(IllegalState, match="cannot be changed"):
        assign_bowler(s, "fal-07")
    with pytest.raises(IllegalState, match="assign a bowler"):
        apply_delivery(make_match(), DOT)


def test_illegal_deliveries_do_not_use_the_bowlers_quota() -> None:
    s = play(make_match(), *[O.wide()] * 10, *[DOT] * 6)
    assert inn(s).bowler_line("fal-06").legal_balls == 6
    assert inn(s).over_no == 2


def test_selection_never_strands_a_five_bowler_side() -> None:
    """With exactly five bowlers every one must bowl four overs, never back to back. After
    fal-07 and fal-08 are used up, rotating fal-09 and fal-10 alone would leave fal-11 needing
    four overs with too few gaps between them. The engine refuses the choice that causes it."""
    a, b = default_teams()
    five = replace(b, players=tuple(non_bowler(p) if p.id == "fal-06" else p for p in b.players))
    state = start_match(MatchSetup(1, a, five, a.id, TossDecision.BAT, 1)).state
    state = bowl_overs(state, ["fal-07", "fal-08"] * 4)
    state = bowl_overs(state, ["fal-09", "fal-10", "fal-09", "fal-10", "fal-09"])
    with pytest.raises(InvalidDelivery, match="no legal bowler"):
        assign_bowler(state, "fal-10")  # over 14
    assert legal_bowler_choices(state) == ("fal-11",)
    finished = bowl_overs(
        state, ["fal-11", "fal-10", "fal-11", "fal-09", "fal-11", "fal-10", "fal-11"]
    )
    assert finished.innings[0].ended is not None  # the innings can still be completed


def test_wicket_events_come_with_the_delivery() -> None:
    result = step(make_match(), caught("fal-05"))
    kinds = [type(e) for e in result.events]
    assert kinds == [DeliveryApplied, WicketFallen]
    wicket = result.events[1]
    assert isinstance(wicket, WicketFallen)
    assert (wicket.wicket_no, wicket.batter_id, wicket.bowler_id) == (1, "mon-01", "fal-06")
