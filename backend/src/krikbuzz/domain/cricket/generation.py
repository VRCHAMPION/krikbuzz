"""Seeded simulation: turns a match state into the next delivery outcome.

Randomness is injected and reconstructible. Each delivery draws from its own generator seeded
by ``(match seed, delivery index, stream name)``, so a restarted process can continue a match
exactly from the saved state without having stored any generator state.
"""

import hashlib
import itertools
import random
from collections.abc import Sequence
from functools import cache

from krikbuzz.domain.cricket.bowling import legal_bowler_choices, overs_bowled
from krikbuzz.domain.cricket.deliveries import (
    BatterEnd,
    DeliveryOutcome,
    DismissalKind,
    Wicket,
    truncate_at_win,
)
from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler
from krikbuzz.domain.cricket.errors import IllegalState
from krikbuzz.domain.cricket.events import StepResult
from krikbuzz.domain.cricket.models import MatchSetup, Player, Team, TossDecision
from krikbuzz.domain.cricket.probabilities import (
    DEFAULT_CONFIG,
    DeliveryContext,
    LegalOutcome,
    ModelConfig,
    dismissal_weights,
    outcome_distribution,
    phase_for_over,
    sample,
)
from krikbuzz.domain.cricket.state import (
    MAX_BOWLER_OVERS,
    MAX_LEGAL_BALLS,
    InningsState,
    MatchState,
    MatchStatus,
)
from krikbuzz.domain.cricket.teams import all_teams, default_teams

WIDE_BOUNDARY = -1  # sentinel key: the wide reached the rope
NO_BALL_BAT_RUNS = {0: 0.40, 1: 0.30, 2: 0.06, 3: 0.01, 4: 0.14, 6: 0.09}
WIDE_EXTRA_RUNS = {0: 0.80, 1: 0.12, 2: 0.02, WIDE_BOUNDARY: 0.06}
BYE_RUNS = {1: 0.70, 2: 0.15, 3: 0.02, 4: 0.13}
RUN_OUT_RUNS = {0: 0.5, 1: 0.5}  # runs completed before a run-out
RUN_OUT_STRIKER_SHARE = 0.6
MAX_STEPS_PER_MATCH = 700  # safety net; a match is about 250 deliveries


def rng_for(seed: int, index: int, stream: str = "delivery") -> random.Random:
    digest = hashlib.sha256(f"{seed}:{stream}:{index}".encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def derive_seed(root_seed: int, cycle_no: int) -> int:
    """Seed for a match cycle, so a whole endless stream is reproducible from one root seed."""
    digest = hashlib.sha256(f"{root_seed}:cycle:{cycle_no}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


@cache
def pitch_for(seed: int) -> float:
    """How batter-friendly the pitch is for this match: -1 (green) to +1 (flat)."""
    return rng_for(seed, 0, "pitch").uniform(-1.0, 1.0)


def make_setup(cycle_no: int, seed: int, teams: tuple[Team, Team] | None = None) -> MatchSetup:
    """A match setup with a seeded toss."""
    team_a, team_b = teams or default_teams()
    rng = rng_for(seed, -1, "toss")
    winner = team_a if rng.random() < 0.5 else team_b
    decision = TossDecision.BAT if rng.random() < 0.45 else TossDecision.BOWL
    return MatchSetup(cycle_no, team_a, team_b, winner.id, decision, seed)


def _shuffled_pairs(root_seed: int, round_no: int, team_count: int) -> list[tuple[int, int]]:
    """Every pairing of teams once, in a seeded order (own Fisher-Yates, so it never depends on
    how a particular Python version implements random.shuffle)."""
    pairs = list(itertools.combinations(range(team_count), 2))
    rng = rng_for(root_seed, round_no, "matchups")
    for i in range(len(pairs) - 1, 0, -1):
        j = int(rng.random() * (i + 1))
        pairs[i], pairs[j] = pairs[j], pairs[i]
    return pairs


def matchup_for(
    root_seed: int, cycle_no: int, teams: Sequence[Team] | None = None
) -> tuple[Team, Team]:
    """The two different teams playing in a cycle.

    Cycles are grouped into rounds in which every pairing appears exactly once, in a seeded
    order. At a round boundary the first pairing is swapped with the second if it would repeat
    the previous cycle's matchup, so the same fixture never runs twice in a row.
    """
    squad = tuple(teams) if teams is not None else all_teams()
    round_no, slot = divmod(cycle_no - 1, len(squad) * (len(squad) - 1) // 2)
    pairs = _shuffled_pairs(root_seed, round_no, len(squad))
    if round_no > 0 and len(pairs) > 2:
        previous_last = _shuffled_pairs(root_seed, round_no - 1, len(squad))[-1]
        if pairs[0] == previous_last:
            pairs[0], pairs[1] = pairs[1], pairs[0]
    first, second = pairs[slot]
    return squad[first], squad[second]


def make_cycle_setup(
    cycle_no: int, root_seed: int, teams: Sequence[Team] | None = None
) -> MatchSetup:
    """Setup for one cycle of the endless stream: rotated teams, derived seed, seeded toss."""
    return make_setup(
        cycle_no, derive_seed(root_seed, cycle_no), matchup_for(root_seed, cycle_no, teams)
    )


def next_setup(previous: MatchSetup, root_seed: int) -> MatchSetup:
    return make_cycle_setup(previous.cycle_no + 1, root_seed)


def _consecutive_illegal(inn: InningsState) -> int:
    count = 0
    for delivery in reversed(inn.deliveries):
        if delivery.is_legal:
            break
        count += 1
    return count


def context_for(state: MatchState) -> DeliveryContext:
    inn = state.current_innings
    assert inn.striker_id is not None
    required_rate: float | None = None
    remaining = MAX_LEGAL_BALLS - inn.legal_balls
    if inn.target is not None and remaining > 0:
        required_rate = max(inn.target - inn.runs, 0) * 6 / remaining
    return DeliveryContext(
        phase=phase_for_over(inn.over_no),
        wickets_lost=inn.wickets,
        batter_balls_faced=inn.batter_line(inn.striker_id).balls,
        required_rate=required_rate,
        free_hit=inn.free_hit_next,
        pitch=pitch_for(state.setup.seed),
        consecutive_illegal=_consecutive_illegal(inn),
    )


def _pick_fielder(fielding: Team, bowler_id: str, rng: random.Random) -> str:
    """Catches and run-outs are spread across the field; the keeper is involved most."""
    weights = {
        p.id: 1.5 if p.id == fielding.keeper_id else 0.6 if p.id == bowler_id else 1.0
        for p in fielding.players
    }
    return sample(weights, rng)


def _wicket_outcome(
    state: MatchState, bowler: Player, free_hit: bool, rng: random.Random
) -> DeliveryOutcome:
    inn = state.current_innings
    fielding = state.setup.team(inn.bowling_team_id)
    kind = sample(dismissal_weights(bowler, free_hit=free_hit), rng)
    if kind is DismissalKind.RUN_OUT:
        runs = sample(RUN_OUT_RUNS, rng)
        end = BatterEnd.STRIKER if rng.random() < RUN_OUT_STRIKER_SHARE else BatterEnd.NON_STRIKER
        fielder = _pick_fielder(fielding, bowler.id, rng)
        return DeliveryOutcome.hit(runs).with_wicket(Wicket(kind, end, fielder))
    if kind is DismissalKind.CAUGHT:
        return DeliveryOutcome.dot().with_wicket(
            Wicket(kind, BatterEnd.STRIKER, _pick_fielder(fielding, bowler.id, rng))
        )
    if kind is DismissalKind.STUMPED:
        return DeliveryOutcome.dot().with_wicket(
            Wicket(kind, BatterEnd.STRIKER, fielding.keeper_id)
        )
    return DeliveryOutcome.dot().with_wicket(Wicket(kind))


def generate_outcome(
    state: MatchState, rng: random.Random, config: ModelConfig = DEFAULT_CONFIG
) -> DeliveryOutcome:
    """Step 1 of the pipeline: propose what happens next. The engine still validates it.

    In a chase, anything the batters would have scored or lost after reaching the target is cut
    off, because the match is over at that moment.
    """
    outcome = _propose_outcome(state, rng, config)
    inn = state.current_innings
    runs_needed = None if inn.target is None else inn.target - inn.runs
    return truncate_at_win(outcome, runs_needed)


def _propose_outcome(state: MatchState, rng: random.Random, config: ModelConfig) -> DeliveryOutcome:
    if state.status is not MatchStatus.LIVE or state.current_innings.ended is not None:
        raise IllegalState("no more deliveries can be generated for this match")
    inn = state.current_innings
    if inn.striker_id is None or inn.current_bowler_id is None:
        raise IllegalState("assign a bowler before generating a delivery")
    setup = state.setup
    batter = setup.player(inn.striker_id)
    bowler = setup.player(inn.current_bowler_id)
    ctx = context_for(state)
    dist = outcome_distribution(batter, bowler, ctx, config)

    roll = rng.random()
    if roll < dist.wide:
        extra = sample(WIDE_EXTRA_RUNS, rng)
        return (
            DeliveryOutcome.wide_boundary()
            if extra == WIDE_BOUNDARY
            else DeliveryOutcome.wide(extra)
        )
    if roll < dist.wide + dist.no_ball:
        return DeliveryOutcome.no_ball(sample(NO_BALL_BAT_RUNS, rng))

    legal = sample(dist.legal, rng)
    match legal:
        case LegalOutcome.WICKET:
            return _wicket_outcome(state, bowler, ctx.free_hit, rng)
        case LegalOutcome.BYE:
            return DeliveryOutcome.bye(sample(BYE_RUNS, rng))
        case LegalOutcome.LEG_BYE:
            return DeliveryOutcome.leg_bye(sample(BYE_RUNS, rng))
        case LegalOutcome.DOT:
            return DeliveryOutcome.dot()
        case LegalOutcome.ONE:
            return DeliveryOutcome.hit(1)
        case LegalOutcome.TWO:
            return DeliveryOutcome.hit(2)
        case LegalOutcome.THREE:
            return DeliveryOutcome.hit(3)
        case LegalOutcome.FOUR:
            return DeliveryOutcome.hit(4)
        case LegalOutcome.SIX:
            return DeliveryOutcome.hit(6)


def select_bowler(state: MatchState, rng: random.Random) -> str:
    """Pick the next bowler from those the rules allow, favouring better bowlers with quota left."""
    choices = legal_bowler_choices(state)
    if not choices:
        raise IllegalState("no legal bowler is available")  # unreachable for validated teams
    inn = state.current_innings
    weights = {
        pid: state.setup.player(pid).bowling * (MAX_BOWLER_OVERS - overs_bowled(inn, pid))
        for pid in choices
    }
    return sample(weights, rng)


def simulate_step(state: MatchState, config: ModelConfig = DEFAULT_CONFIG) -> StepResult:
    """Play one delivery (choosing the bowler first if an over is starting)."""
    seed, index = state.setup.seed, state.delivery_count
    if state.needs_bowler:
        state = assign_bowler(state, select_bowler(state, rng_for(seed, index, "bowler")))
    outcome = generate_outcome(state, rng_for(seed, index), config)
    return apply_delivery(state, outcome)


def simulate_match(state: MatchState, config: ModelConfig = DEFAULT_CONFIG) -> MatchState:
    """Play a match to its conclusion from the given state."""
    for _ in range(MAX_STEPS_PER_MATCH):
        if state.status is MatchStatus.COMPLETED:
            return state
        state = simulate_step(state, config).state
    raise IllegalState("match did not finish within the step limit")
