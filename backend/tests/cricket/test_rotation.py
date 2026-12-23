"""Four fictional teams and the seeded, non-repeating rotation of matchups."""

import itertools

import pytest

from krikbuzz.domain.cricket.engine import start_match
from krikbuzz.domain.cricket.generation import (
    make_cycle_setup,
    make_setup,
    matchup_for,
    next_setup,
    simulate_match,
)
from krikbuzz.domain.cricket.invariants import check_invariants
from krikbuzz.domain.cricket.models import Role
from krikbuzz.domain.cricket.state import MatchStatus
from krikbuzz.domain.cricket.teams import all_teams, default_teams, validate_setup, validate_team


def pair_ids(root: int, cycle: int) -> tuple[str, str]:
    a, b = matchup_for(root, cycle)
    return a.id, b.id


def test_there_are_four_valid_fictional_teams() -> None:
    teams = all_teams()
    assert [t.name for t in teams] == [
        "Indus Monsoons", "Outback Falcons", "Cape Strikers", "Thames Royals",
    ]  # fmt: skip
    for team in teams:
        validate_team(team)
        assert len(team.players) == 11
    assert default_teams() == (teams[0], teams[1])  # existing fixtures keep their pair


def test_player_and_team_identifiers_are_unique_and_stable() -> None:
    teams = all_teams()
    assert len({t.id for t in teams}) == 4 and len({t.code for t in teams}) == 4
    ids = [p.id for t in teams for p in t.players]
    names = [p.name for t in teams for p in t.players]
    assert len(ids) == len(set(ids)) == 44 and len(names) == len(set(names))
    assert all(p.id.startswith(t.id + "-") for t in teams for p in t.players)


@pytest.mark.parametrize("team", all_teams(), ids=lambda t: t.code)
def test_every_team_has_sound_bowling_options(team) -> None:  # type: ignore[no-untyped-def]
    bowlers = team.bowler_ids
    assert len(bowlers) >= 5  # enough to bowl 20 overs at 4 each, never back to back
    assert team.keeper_id not in bowlers
    assert {p.role for p in team.players} >= {
        Role.BATTER,
        Role.WICKETKEEPER,
        Role.ALL_ROUNDER,
        Role.BOWLER,
    }
    styles = {team.player(b).style for b in bowlers}
    assert len(styles) >= 3  # a mix of pace and spin


def test_teams_are_distinct_but_balanced() -> None:
    def strength(team) -> tuple[float, float]:  # type: ignore[no-untyped-def]
        batting = sum(p.batting for p in team.players) / 11
        bowling = sum(team.player(b).bowling for b in team.bowler_ids) / len(team.bowler_ids)
        return batting, bowling

    ratings = [strength(t) for t in all_teams()]
    assert len(set(ratings)) == 4  # not clones
    for batting, bowling in ratings:  # but no team is far stronger than another
        assert abs(batting - ratings[0][0]) < 4 and abs(bowling - ratings[0][1]) < 4


def test_no_team_ever_plays_itself_and_every_matchup_is_valid() -> None:
    for cycle in range(1, 80):
        setup = make_cycle_setup(cycle, root_seed=7)
        assert setup.team_a.id != setup.team_b.id
        validate_setup(setup)


def test_rotation_is_reproducible_for_the_same_seed_and_cycle() -> None:
    assert [pair_ids(5, c) for c in range(1, 40)] == [pair_ids(5, c) for c in range(1, 40)]
    assert make_cycle_setup(9, 5) == make_cycle_setup(9, 5)
    assert next_setup(make_cycle_setup(3, 5), 5) == make_cycle_setup(4, 5)
    assert [pair_ids(5, c) for c in range(1, 25)] != [pair_ids(6, c) for c in range(1, 25)]


def test_each_round_of_six_cycles_plays_every_pairing_once() -> None:
    for round_no in range(5):
        cycles = range(round_no * 6 + 1, round_no * 6 + 7)
        pairs = {frozenset(pair_ids(11, c)) for c in cycles}
        assert pairs == {
            frozenset(p) for p in itertools.combinations(("mon", "fal", "cap", "tha"), 2)
        }


def test_the_same_matchup_never_runs_twice_in_a_row() -> None:
    for root in range(25):
        sequence = [frozenset(pair_ids(root, c)) for c in range(1, 121)]
        assert all(a != b for a, b in itertools.pairwise(sequence)), f"repeat with root seed {root}"


def test_a_run_of_cycles_uses_all_four_teams() -> None:
    seen = {team_id for c in range(1, 13) for team_id in pair_ids(2026, c)}
    assert seen == {"mon", "fal", "cap", "tha"}
    # the toss and seed still vary independently of the pairing
    assert len({make_cycle_setup(c, 2026).seed for c in range(1, 13)}) == 12


def test_every_ordered_pairing_plays_a_complete_valid_match() -> None:
    for seed, (team_a, team_b) in enumerate(itertools.permutations(all_teams(), 2), start=1):
        setup = make_setup(1, seed=seed, teams=(team_a, team_b))
        final = simulate_match(start_match(setup).state)
        assert final.status is MatchStatus.COMPLETED and final.result is not None
        check_invariants(final, deep=True)
        for innings in final.innings:
            assert max(b.legal_balls for b in innings.bowlers) <= 24
