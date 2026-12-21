from dataclasses import replace

import pytest

from krikbuzz.domain.cricket.deliveries import DeliveryOutcome as O
from krikbuzz.domain.cricket.deliveries import DismissalKind, Wicket
from krikbuzz.domain.cricket.state import BatterStatus
from krikbuzz.domain.cricket.stats import (
    batting_card,
    best_bowling,
    bowling_card,
    current_partnership,
    dismissal_text,
    over_by_over,
    overs_display,
    recent_deliveries,
    runs_per_over,
    strike_rate,
    team_stats,
    top_scorers,
)
from tests.cricket.helpers import (
    DOT,
    bowl_overs,
    bowled,
    caught,
    finish_first_innings,
    inn,
    make_match,
    play,
    run_out,
)


def test_overs_display_uses_cricket_notation() -> None:
    shown = [overs_display(n) for n in (0, 1, 5, 6, 75, 119, 120)]
    assert shown == ["0.0", "0.1", "0.5", "1.0", "12.3", "19.5", "20.0"]


def test_run_rate_uses_legal_balls_not_displayed_overs() -> None:
    # 110 runs from 75 legal balls displays as 12.3 overs, but the rate is 110 * 6 / 75.
    assert runs_per_over(110, 75) == 8.8
    assert round(110 / 12.3, 2) != 8.8  # reading "12.3" as a decimal gives the wrong answer
    stats = team_stats(replace(inn(make_match()), runs=110, legal_balls=75))
    assert (stats.overs, stats.run_rate, stats.balls_remaining) == ("12.3", 8.8, 45)


def test_statistics_are_unavailable_rather_than_zero_before_the_first_ball() -> None:
    s = make_match()
    stats = team_stats(inn(s))
    assert (stats.overs, stats.run_rate, stats.target, stats.required_run_rate) == (
        "0.0", None, None, None,
    )  # fmt: skip
    assert strike_rate(0, 0) is None and runs_per_over(0, 0) is None
    row = batting_card(s, inn(s))[0]
    assert row.strike_rate is None and row.status is BatterStatus.AT_CREASE
    assert top_scorers(inn(s)) == () and best_bowling(inn(s)) == ()
    assert bowling_card(s, inn(s)) == ()


def test_second_innings_required_rate_and_target() -> None:
    s = finish_first_innings(make_match(), *[O.hit(6)] * 5, O.hit(1))  # 31, so target 32
    s = play(s, O.hit(6), DOT, DOT)
    stats = team_stats(inn(s))
    assert (stats.target, stats.runs_required, stats.balls_remaining) == (32, 26, 117)
    assert stats.required_run_rate == runs_per_over(26, 117)


def test_team_statistics_include_extras_and_boundaries() -> None:
    s = play(make_match(), O.hit(4), O.hit(6), O.wide(), O.no_ball(4), O.bye(1), O.leg_bye(2))
    stats = team_stats(inn(s))
    assert (stats.fours, stats.sixes) == (2, 1)  # the no-ball four counts; byes never do
    extras = stats.extras
    assert (extras.wides, extras.no_balls, extras.byes, extras.leg_byes) == (1, 1, 1, 2)
    assert stats.extras_total == 5
    assert stats.runs == 4 + 6 + 1 + (1 + 4) + 1 + 2


def test_batting_and_bowling_cards() -> None:
    s = play(make_match(), O.hit(4), O.hit(1), O.wide(), caught("fal-05"))
    first, second, third = batting_card(s, inn(s))[:3]
    assert (first.name, first.runs, first.balls, first.fours, first.strike_rate) == (
        "Aarav Khanna", 5, 2, 1, 250.0,
    )  # fmt: skip
    assert (second.status, second.runs, second.balls, second.strike_rate) == (
        BatterStatus.OUT, 0, 1, 0.0,
    )  # fmt: skip
    assert second.dismissal == "c Finn Ashworth b Mason Garrity"
    assert third.status is BatterStatus.AT_CREASE and third.strike_rate is None
    assert batting_card(s, inn(s))[10].status is BatterStatus.YET_TO_BAT

    (bowler,) = bowling_card(s, inn(s))
    assert (bowler.name, bowler.overs, bowler.runs, bowler.wickets, bowler.wides) == (
        "Mason Garrity", "0.3", 6, 1, 1,
    )  # fmt: skip
    assert bowler.economy == 12.0  # 6 runs from 3 legal balls


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (bowled(), "b Mason Garrity"),
        (caught("fal-05"), "c Finn Ashworth b Mason Garrity"),
        (caught("fal-06"), "c & b Mason Garrity"),
        (O.dot().with_wicket(Wicket(DismissalKind.LBW)), "lbw b Mason Garrity"),
        (
            O.dot().with_wicket(Wicket(DismissalKind.STUMPED, fielder_id="fal-05")),
            "st Finn Ashworth b Mason Garrity",
        ),
        (run_out(fielder_id="fal-03"), "run out (Riley Tarrant)"),
    ],
)
def test_dismissal_text(outcome: O, expected: str) -> None:
    s = play(make_match(), outcome)  # the first bowler chosen automatically is fal-06
    assert dismissal_text(s, inn(s), "mon-01") == expected
    assert dismissal_text(s, inn(s), "mon-02") is None


def test_fall_of_wickets_partnership_and_over_totals() -> None:
    s = play(make_match(), O.hit(1), O.hit(2), bowled(), *[DOT] * 3)  # over 1 ends on 3 runs
    i = inn(s)
    fow = [(f.wicket_no, f.team_runs, f.batter_id, f.partnership_runs) for f in i.fall_of_wickets]
    assert fow == [(1, 3, "mon-02", 3)]
    partnership = current_partnership(i)
    assert partnership is not None and partnership.balls == 3 and partnership.runs == 0
    summary = over_by_over(i)[0]
    assert (summary.runs, summary.wickets, summary.legal_balls) == (3, 1, 6)


def test_recent_deliveries_are_the_latest_in_order() -> None:
    s = play(make_match(), *[DOT] * 4, O.hit(4), O.hit(6))
    assert [d.label for d in recent_deliveries(inn(s), 3)] == ["0.4", "0.5", "0.6"]
    assert recent_deliveries(inn(s), 0) == ()


def test_top_scorers_include_ties() -> None:
    assert top_scorers(inn(play(make_match(), O.hit(4), O.hit(1)))) == ("mon-01",)
    tie = play(make_match(), O.hit(1), O.hit(1))  # each opener scores one
    assert top_scorers(inn(tie)) == ("mon-01", "mon-02")


def test_best_bowling_prefers_wickets_then_fewer_runs_and_keeps_ties() -> None:
    expensive_then_tight = bowl_overs(
        bowl_overs(make_match(), ["fal-06"], O.hit(1)), ["fal-07"], DOT
    )
    assert best_bowling(inn(expensive_then_tight)) == ("fal-07",)
    level = bowl_overs(make_match(), ["fal-06", "fal-07"], DOT)
    assert best_bowling(inn(level)) == ("fal-06", "fal-07")
    wickets = play(bowl_overs(make_match(), ["fal-06"], DOT), bowled(), bowled())
    assert best_bowling(inn(wickets)) == ("fal-07",)
