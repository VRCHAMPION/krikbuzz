from dataclasses import replace

import pytest

from krikbuzz.domain.cricket.errors import InvalidTeam
from krikbuzz.domain.cricket.models import MatchSetup, Role, Team, TossDecision
from krikbuzz.domain.cricket.teams import default_teams, validate_setup, validate_team
from tests.cricket.helpers import edit_player, non_bowler


@pytest.mark.parametrize("team", default_teams(), ids=lambda t: t.code)
def test_default_teams_are_valid_and_credible(team: Team) -> None:
    validate_team(team)
    assert len(team.players) == 11
    assert len(team.bowler_ids) >= 5
    keeper = team.player(team.keeper_id)
    assert keeper.role is Role.WICKETKEEPER and not keeper.can_bowl
    assert team.batting_order[0] == team.players[0].id  # openers first


def test_default_teams_use_fictional_distinct_identities() -> None:
    a, b = default_teams()
    assert a.id != b.id and a.name != b.name
    assert not {p.id for p in a.players} & {p.id for p in b.players}


def broken(team: Team, **changes: object) -> Team:
    return replace(team, **changes)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("label", "build", "message"),
    [
        ("ten players", lambda t: broken(t, players=t.players[:10]), "exactly 11"),
        ("duplicate id", lambda t: edit_player(t, "mon-02", id="mon-01"), "ids must be unique"),
        (
            "duplicate name",
            lambda t: edit_player(t, "mon-02", name="Aarav Khanna"),
            "names must be unique",
        ),
        (
            "bad positions",
            lambda t: edit_player(t, "mon-02", batting_position=1),
            "batting positions",
        ),
        (
            "two keepers",
            lambda t: edit_player(t, "mon-01", role=Role.WICKETKEEPER),
            "one wicketkeeper",
        ),
        ("no keeper", lambda t: edit_player(t, "mon-05", role=Role.BATTER), "one wicketkeeper"),
        (
            "keeper bowls",
            lambda t: edit_player(
                t,
                "mon-05",
                bowling=60,
                discipline=60,
                wicket_taking=60,
                style=t.player("mon-06").style,
            ),
            "keeper cannot bowl",
        ),
        ("rating above 100", lambda t: edit_player(t, "mon-01", batting=101), "expected 1-100"),
        ("rating below 1", lambda t: edit_player(t, "mon-01", power=0), "expected 1-100"),
        (
            "bowler without style",
            lambda t: edit_player(t, "mon-07", style=None),
            "needs discipline",
        ),
        (
            "non-bowler with style",
            lambda t: edit_player(t, "mon-01", style=t.player("mon-07").style),
            "bowling rating of 0",
        ),
        (
            "only four bowlers",
            lambda t: broken(
                t,
                players=tuple(
                    non_bowler(p) if p.id in {"mon-06", "mon-07"} else p for p in t.players
                ),
            ),
            "at least 5 bowlers",
        ),
    ],
)
def test_invalid_teams_fail_with_clear_errors(label: str, build, message: str) -> None:  # type: ignore[no-untyped-def]
    team = default_teams()[0]
    with pytest.raises(InvalidTeam, match=message):
        validate_team(build(team))


def test_setup_validation() -> None:
    a, b = default_teams()
    ok = MatchSetup(1, a, b, a.id, TossDecision.BAT, 1)
    validate_setup(ok)
    with pytest.raises(InvalidTeam, match="cycle number"):
        validate_setup(replace(ok, cycle_no=0))
    with pytest.raises(InvalidTeam, match="two different teams"):
        validate_setup(MatchSetup(1, a, a, a.id, TossDecision.BAT, 1))
    with pytest.raises(InvalidTeam, match="toss winner"):
        validate_setup(replace(ok, toss_winner_id="nobody"))
    clash = edit_player(b, "fal-01", id="mon-01")
    with pytest.raises(InvalidTeam, match="share player ids"):
        validate_setup(MatchSetup(1, a, clash, a.id, TossDecision.BAT, 1))


def test_toss_decides_who_bats_first() -> None:
    a, b = default_teams()
    assert MatchSetup(1, a, b, a.id, TossDecision.BAT, 1).batting_first.id == a.id
    assert MatchSetup(1, a, b, a.id, TossDecision.BOWL, 1).batting_first.id == b.id
