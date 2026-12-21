"""Seeded simulation: determinism, recovery, probability validity and loose realism guards."""

import itertools
import random

import pytest

from krikbuzz.domain.cricket import verify
from krikbuzz.domain.cricket.deliveries import DeliveryOutcome as O
from krikbuzz.domain.cricket.deliveries import outcome_problems
from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler, start_match
from krikbuzz.domain.cricket.generation import (
    derive_seed,
    generate_outcome,
    make_setup,
    next_setup,
    rng_for,
    select_bowler,
    simulate_match,
    simulate_step,
)
from krikbuzz.domain.cricket.invariants import check_invariants
from krikbuzz.domain.cricket.models import Player, Role
from krikbuzz.domain.cricket.probabilities import (
    DEFAULT_CONFIG,
    DeliveryContext,
    LegalOutcome,
    Phase,
    outcome_distribution,
    phase_for_over,
)
from krikbuzz.domain.cricket.state import MatchState, MatchStatus
from krikbuzz.domain.cricket.teams import default_teams
from tests.cricket.helpers import make_match, play


def fresh(seed: int, cycle: int = 1) -> MatchState:
    return start_match(make_setup(cycle, seed)).state


def test_identical_seeds_produce_identical_matches() -> None:
    a, b = simulate_match(fresh(2026)), simulate_match(fresh(2026))
    assert a.to_dict() == b.to_dict()
    assert simulate_match(fresh(2027)).to_dict() != a.to_dict()


def test_randomness_is_reconstructible_from_seed_and_delivery_index() -> None:
    assert rng_for(5, 12).random() == rng_for(5, 12).random()
    assert rng_for(5, 12).random() != rng_for(5, 13).random()
    assert rng_for(5, 12, "bowler").random() != rng_for(5, 12, "delivery").random()
    assert derive_seed(1, 2) == derive_seed(1, 2) != derive_seed(1, 3)


def test_global_random_state_is_never_used() -> None:
    random.seed(1)
    a = simulate_match(fresh(11)).to_dict()
    random.seed(2)
    random.random()
    assert simulate_match(fresh(11)).to_dict() == a


def test_a_match_can_resume_from_any_point() -> None:
    states = [fresh(31)]
    while states[-1].status is MatchStatus.LIVE:
        states.append(simulate_step(states[-1]).state)
    final = states[-1]
    for cut in (1, 7, 60, 130, len(states) - 2):
        assert simulate_match(states[cut]).to_dict() == final.to_dict()


def test_toss_and_cycle_setup_are_seeded() -> None:
    assert make_setup(1, 9) == make_setup(1, 9)
    follow = next_setup(make_setup(1, 9), root_seed=42)
    assert follow.cycle_no == 2 and follow.seed == derive_seed(42, 2)


def test_generated_outcomes_always_pass_the_rules() -> None:
    """Drive thousands of generated balls through validation, in every phase and innings."""
    checked = 0
    for seed in range(25):
        state = fresh(seed)
        while state.status is MatchStatus.LIVE:
            if state.needs_bowler:
                bowler = select_bowler(state, rng_for(seed, state.delivery_count, "bowler"))
                state = assign_bowler(state, bowler)
            outcome = generate_outcome(state, rng_for(seed, state.delivery_count))
            assert outcome_problems(outcome, free_hit=state.current_innings.free_hit_next) == []
            state = apply_delivery(state, outcome).state
            checked += 1
    assert checked > 5000


def test_complete_matches_hold_every_invariant() -> None:
    for seed in range(15):
        final = simulate_match(fresh(seed, cycle=seed + 1))
        check_invariants(final, deep=True)
        assert final.result is not None and len(final.innings) == 2


def test_no_endless_runs_of_illegal_deliveries() -> None:
    longest = 0
    for seed in range(20):
        state = fresh(seed)
        run = 0
        while state.status is MatchStatus.LIVE:
            step_result = simulate_step(state)
            state = step_result.state
            assert step_result.delivery is not None
            run = 0 if step_result.delivery.is_legal else run + 1
            longest = max(longest, run)
    assert longest <= DEFAULT_CONFIG.max_consecutive_illegal


# --- probability model ----------------------------------------------------------------------


def player(**overrides: int) -> Player:
    base = {
        "id": "p", "name": "P", "role": Role.ALL_ROUNDER, "batting_position": 1,
        "batting": 50, "power": 50, "rotation": 50, "aggression": 50,
        "bowling": 50, "discipline": 50, "wicket_taking": 50,
    }  # fmt: skip
    base.update(overrides)
    return Player(**base)  # type: ignore[arg-type]


def context(**overrides: object) -> DeliveryContext:
    base: dict[str, object] = {
        "phase": Phase.MIDDLE, "wickets_lost": 2, "batter_balls_faced": 15,
        "required_rate": None, "free_hit": False, "pitch": 0.0, "consecutive_illegal": 0,
    }  # fmt: skip
    base.update(overrides)
    return DeliveryContext(**base)  # type: ignore[arg-type]


def test_phases_follow_the_overs() -> None:
    assert [phase_for_over(o) for o in (1, 6, 7, 15, 16, 20)] == [
        Phase.POWERPLAY, Phase.POWERPLAY, Phase.MIDDLE, Phase.MIDDLE, Phase.DEATH, Phase.DEATH,
    ]  # fmt: skip


def test_distributions_are_normalised_and_positive() -> None:
    for batting, bowling, phase, fh in itertools.product(
        (1, 50, 100), (1, 50, 100), Phase, (False, True)
    ):
        dist = outcome_distribution(
            player(batting=batting, power=batting),
            player(bowling=bowling),
            context(phase=phase, free_hit=fh),
        )
        assert all(p > 0 for p in dist.legal.values())
        assert sum(dist.legal.values()) == pytest.approx(1.0)
        assert 0 <= dist.wide + dist.no_ball <= DEFAULT_CONFIG.max_illegal_rate


def mean_runs(dist) -> float:  # type: ignore[no-untyped-def]
    values = {
        LegalOutcome.ONE: 1,
        LegalOutcome.TWO: 2,
        LegalOutcome.THREE: 3,
        LegalOutcome.FOUR: 4,
        LegalOutcome.SIX: 6,
    }
    return sum(dist.legal[o] * v for o, v in values.items())


def test_contextual_effects_point_the_expected_way() -> None:
    avg, ctx = player(), context()
    base = outcome_distribution(avg, avg, ctx)
    strong = outcome_distribution(player(batting=85, power=85), avg, ctx)
    weak = outcome_distribution(player(batting=20, power=25), avg, ctx)
    assert mean_runs(strong) > mean_runs(base) > mean_runs(weak)
    assert weak.legal[LegalOutcome.WICKET] > strong.legal[LegalOutcome.WICKET]

    great = player(bowling=85, wicket_taking=85, discipline=85)
    assert (
        outcome_distribution(avg, great, ctx).legal[LegalOutcome.WICKET]
        > base.legal[LegalOutcome.WICKET]
    )
    assert outcome_distribution(avg, great, ctx).wide < base.wide  # discipline lowers wides

    pp = outcome_distribution(avg, avg, context(phase=Phase.POWERPLAY))
    mid = outcome_distribution(avg, avg, context(phase=Phase.MIDDLE))
    death = outcome_distribution(avg, avg, context(phase=Phase.DEATH))
    assert pp.legal[LegalOutcome.FOUR] > mid.legal[LegalOutcome.FOUR]
    assert mid.legal[LegalOutcome.ONE] > pp.legal[LegalOutcome.ONE]  # more rotation in the middle
    assert death.legal[LegalOutcome.SIX] > mid.legal[LegalOutcome.SIX]
    assert death.legal[LegalOutcome.WICKET] > mid.legal[LegalOutcome.WICKET]

    chasing = outcome_distribution(avg, avg, context(required_rate=14.0))
    assert chasing.legal[LegalOutcome.SIX] > base.legal[LegalOutcome.SIX]
    assert chasing.legal[LegalOutcome.WICKET] > base.legal[LegalOutcome.WICKET]

    new_batter = outcome_distribution(avg, avg, context(batter_balls_faced=0))
    assert new_batter.legal[LegalOutcome.WICKET] > base.legal[LegalOutcome.WICKET]

    free_hit = outcome_distribution(avg, avg, context(free_hit=True))
    assert free_hit.legal[LegalOutcome.SIX] > base.legal[LegalOutcome.SIX]
    assert free_hit.legal[LegalOutcome.WICKET] < base.legal[LegalOutcome.WICKET] / 5  # run-out only


def test_a_free_hit_can_only_produce_run_out_wickets() -> None:
    from krikbuzz.domain.cricket.deliveries import DismissalKind

    state = play(make_match(), O.no_ball())
    seen: set[DismissalKind] = set()
    for i in range(4000):
        outcome = generate_outcome(state, random.Random(i))
        if outcome.wicket is not None:
            seen.add(outcome.wicket.kind)
    assert seen <= {DismissalKind.RUN_OUT}


def test_all_default_teams_pair_up_in_the_simulator() -> None:
    a, b = default_teams()
    assert (
        simulate_match(start_match(make_setup(1, 3, (b, a))).state).status is MatchStatus.COMPLETED
    )


# --- verification command -----------------------------------------------------------------------


def test_verification_command_runs_clean_on_a_small_batch() -> None:
    report = verify.run(matches=12, root_seed=1)
    assert report["matches_completed"] == 12
    assert report["failed_simulations"] == 0 and report["invalid_state_count"] == 0
    assert verify.main(["--matches", "3", "--seed", "4"]) == 0
