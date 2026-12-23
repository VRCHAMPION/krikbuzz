"""Property-based tests: random but valid play must always keep the engine consistent."""

import json

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from krikbuzz.domain.cricket.bowling import legal_bowler_choices
from krikbuzz.domain.cricket.deliveries import (
    BatterEnd,
    DismissalKind,
    Wicket,
    chronology_problems,
    outcome_problems,
)
from krikbuzz.domain.cricket.deliveries import DeliveryOutcome as O
from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler, replay, start_match
from krikbuzz.domain.cricket.generation import make_setup, simulate_match
from krikbuzz.domain.cricket.invariants import check_invariants
from krikbuzz.domain.cricket.state import MatchState, MatchStatus
from krikbuzz.domain.cricket.stats import overs_display, runs_per_over
from tests.cricket.helpers import make_match

SLOW = settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])

QUIET = [
    O.dot(), O.hit(1), O.hit(2), O.hit(3), O.hit(4), O.hit(6), O.bye(1), O.bye(2), O.bye(4),
    O.leg_bye(1), O.leg_bye(3), O.wide(), O.wide(1), O.wide(2), O.wide_boundary(),
    O.no_ball(), O.no_ball(1), O.no_ball(4), O.no_ball(6),
]  # fmt: skip


def candidates(state: MatchState) -> list[O]:
    """Every supported outcome that is valid right now, with ordinary balls far more common."""
    inn = state.current_innings
    free_hit = inn.free_hit_next
    fielding = state.setup.team(inn.bowling_team_id)
    keeper = fielding.keeper_id
    fielders = [p.id for p in fielding.players]
    pool = [o for o in QUIET if not outcome_problems(o, free_hit=free_hit)] * 6
    wickets: list[O] = []
    for end in BatterEnd:
        for runs in (0, 1):
            for fielder in fielders[:3]:
                for base in (O.hit(runs), O.wide(), O.no_ball(runs), O.bye(1)):
                    wickets.append(base.with_wicket(Wicket(DismissalKind.RUN_OUT, end, fielder)))
    for fielder in fielders[:3]:
        wickets.append(O.dot().with_wicket(Wicket(DismissalKind.CAUGHT, fielder_id=fielder)))
    wickets.append(O.dot().with_wicket(Wicket(DismissalKind.BOWLED)))
    wickets.append(O.dot().with_wicket(Wicket(DismissalKind.LBW)))
    wickets.append(O.dot().with_wicket(Wicket(DismissalKind.STUMPED, fielder_id=keeper)))
    wickets.append(O.wide().with_wicket(Wicket(DismissalKind.STUMPED, fielder_id=keeper)))
    pool += [o for o in wickets if not outcome_problems(o, free_hit=free_hit)]
    # In a chase, nothing may happen after the winning run (see the chronology rules).
    need = None if inn.target is None else inn.target - inn.runs
    return [o for o in pool if not chronology_problems(o, need)]


def all_deliveries(state: MatchState):  # type: ignore[no-untyped-def]
    return [d for i in state.innings for d in i.deliveries]


@SLOW
@given(st.data(), st.sampled_from(["mon", "fal"]))
def test_random_valid_play_keeps_every_invariant(data: st.DataObject, first: str) -> None:
    state = make_match(first)
    for _ in range(600):
        if state.status is MatchStatus.COMPLETED:
            break
        before = state.current_innings
        if state.needs_bowler:
            state = assign_bowler(state, data.draw(st.sampled_from(legal_bowler_choices(state))))
            before = state.current_innings
        outcome = data.draw(st.sampled_from(candidates(state)))
        step = apply_delivery(state, outcome)
        after = step.state.innings[before.number - 1]

        # legal ball count rises exactly once per legal ball and never for an illegal one
        assert after.legal_balls == before.legal_balls + int(outcome.is_legal)
        assert after.attempts == before.attempts + 1
        assert after.runs == before.runs + outcome.total_runs
        # strike rotates exactly on odd physical runs (before the end-of-over swap)
        d = step.delivery
        assert d is not None
        if outcome.wicket is None and after.ended is None and d.legal_in_over < 6:
            odd = outcome.physical_runs % 2 == 1
            expected = (
                (before.non_striker_id, before.striker_id)
                if odd
                else (before.striker_id, before.non_striker_id)
            )
            assert (after.striker_id, after.non_striker_id) == expected
        state = step.state
        check_invariants(state)
    check_invariants(state, deep=True)

    # replaying the recorded deliveries rebuilds exactly the same match
    rebuilt = replay(state.setup, all_deliveries(state))
    assert rebuilt.to_dict() == state.to_dict()
    assert MatchState.from_dict(json.loads(json.dumps(state.to_dict()))) == state


@SLOW
@given(st.integers(min_value=0, max_value=2**40), st.integers(min_value=1, max_value=50))
def test_any_seed_simulates_a_valid_complete_match(seed: int, cycle: int) -> None:
    final = simulate_match(start_match(make_setup(cycle, seed)).state)
    check_invariants(final, deep=True)
    assert final.status is MatchStatus.COMPLETED and final.result is not None
    first, second = final.innings
    assert first.legal_balls <= 120 and second.legal_balls <= 120
    assert second.runs <= (second.target or 0) + 6  # at most a six off a no-ball past the target
    for inn in final.innings:
        assert all(b.legal_balls <= 24 for b in inn.bowlers)
        assert inn.extras.total >= 0 and inn.wickets <= 10
    assert all(d.innings_end is None for d in first.deliveries[:-1])
    assert replay(final.setup, all_deliveries(final)).to_dict() == final.to_dict()


@given(st.integers(min_value=0, max_value=120))
def test_overs_display_round_trips_to_legal_balls(legal_balls: int) -> None:
    overs, balls = overs_display(legal_balls).split(".")
    assert int(overs) * 6 + int(balls) == legal_balls and int(balls) < 6


@given(st.integers(min_value=0, max_value=300), st.integers(min_value=1, max_value=120))
def test_run_rate_is_runs_per_six_legal_balls(runs: int, legal_balls: int) -> None:
    assert runs_per_over(runs, legal_balls) == round(runs * 6 / legal_balls, 2)
