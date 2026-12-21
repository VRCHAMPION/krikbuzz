"""Outcome probabilities for the simulator.

The model is deliberately simple and hand-tuned; it is *not* trained on cricket data.

Every legal-ball outcome starts from a base weight (a neutral T20 ball). Context features
(player ratings, phase, wickets, chase pressure, pitch, free hit) then scale each weight by
``exp(sum(coefficient * feature))``. Because the factor is an exponential it is always
positive, so probabilities can never be negative, and the weights are normalised at the end.

Features are centred: ratings use (rating - 50) / 50, so an average player contributes 0.
Read the COEFFICIENTS table row by row: "FOUR: power +0.5" means each 0.1 of power-hitting
above average makes a four about 5% more likely.
"""

import math
import random
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from krikbuzz.domain.cricket.deliveries import DismissalKind
from krikbuzz.domain.cricket.models import Player

MAX_LOG_ADJUSTMENT = 2.0  # caps any single outcome's multiplier at about 7x or 1/7x


class Phase(StrEnum):
    POWERPLAY = "powerplay"  # overs 1-6
    MIDDLE = "middle"  # overs 7-15
    DEATH = "death"  # overs 16-20


def phase_for_over(over_no: int) -> Phase:
    if over_no <= 6:
        return Phase.POWERPLAY
    return Phase.MIDDLE if over_no <= 15 else Phase.DEATH


class LegalOutcome(StrEnum):
    DOT = "dot"
    ONE = "one"
    TWO = "two"
    THREE = "three"
    FOUR = "four"
    SIX = "six"
    WICKET = "wicket"
    BYE = "bye"
    LEG_BYE = "leg_bye"


@dataclass(frozen=True, slots=True)
class DeliveryContext:
    phase: Phase
    wickets_lost: int
    batter_balls_faced: int  # familiarity: new batters are more vulnerable
    required_rate: float | None  # runs per over needed; None in the first innings
    free_hit: bool
    pitch: float  # -1 bowler-friendly ... +1 batter-friendly, fixed for the whole match
    consecutive_illegal: int  # wides/no-balls bowled in a row just now


@dataclass(frozen=True, slots=True)
class Distribution:
    wide: float
    no_ball: float
    legal: dict[LegalOutcome, float]  # normalised: sums to 1 across legal outcomes


BASE_WEIGHTS: dict[LegalOutcome, float] = {
    LegalOutcome.DOT: 0.335,
    LegalOutcome.ONE: 0.365,
    LegalOutcome.TWO: 0.075,
    LegalOutcome.THREE: 0.008,
    LegalOutcome.FOUR: 0.108,
    LegalOutcome.SIX: 0.040,
    LegalOutcome.WICKET: 0.037,
    LegalOutcome.BYE: 0.004,
    LegalOutcome.LEG_BYE: 0.008,
}

# Log-weight coefficients per outcome and feature (see module docstring).
COEFFICIENTS: dict[LegalOutcome, dict[str, float]] = {
    LegalOutcome.DOT: {
        "bat": -0.35,
        "power": -0.10,
        "rotation": -0.45,
        "aggression": -0.15,
        "bowl": 0.35,
        "discipline": 0.25,
        "new": 0.20,
        "wickets_lost": 0.15,
        "pressure": -0.20,
        "pitch": -0.15,
        "powerplay": -0.12,
        "middle": 0.05,
        "death": -0.20,
        "free_hit": -0.90,
    },
    LegalOutcome.ONE: {
        "bat": 0.15,
        "rotation": 0.50,
        "aggression": -0.10,
        "bowl": -0.10,
        "powerplay": -0.05,
        "middle": 0.25,
        "death": -0.15,
        "free_hit": -0.30,
    },
    LegalOutcome.TWO: {
        "bat": 0.20,
        "power": 0.10,
        "rotation": 0.35,
        "middle": 0.10,
        "death": 0.05,
        "free_hit": -0.10,
    },
    LegalOutcome.THREE: {"rotation": 0.20},
    LegalOutcome.FOUR: {
        "bat": 0.35,
        "power": 0.35,
        "aggression": 0.30,
        "bowl": -0.35,
        "discipline": -0.35,
        "new": -0.35,
        "wickets_lost": -0.30,
        "pressure": 0.35,
        "pitch": 0.25,
        "powerplay": 0.28,
        "middle": -0.20,
        "death": 0.20,
        "free_hit": 0.55,
    },
    LegalOutcome.SIX: {
        "bat": 0.30,
        "power": 0.75,
        "aggression": 0.55,
        "bowl": -0.35,
        "discipline": -0.20,
        "new": -0.50,
        "wickets_lost": -0.50,
        "pressure": 0.45,
        "pitch": 0.25,
        "powerplay": 0.10,
        "middle": -0.15,
        "death": 0.45,
        "free_hit": 0.70,
    },
    LegalOutcome.WICKET: {
        "bat": -0.60,
        "aggression": 0.45,
        "wicket_taking": 0.65,
        "discipline": 0.10,
        "new": 0.35,
        "pressure": 0.40,
        "pitch": -0.25,
        "powerplay": -0.10,
        "middle": -0.05,
        "death": 0.30,
    },
    LegalOutcome.BYE: {},
    LegalOutcome.LEG_BYE: {},
}
# How a wicket happens. Stumpings are far more likely against spin.
DISMISSAL_BASE: dict[DismissalKind, float] = {
    DismissalKind.BOWLED: 0.21,
    DismissalKind.CAUGHT: 0.57,
    DismissalKind.LBW: 0.10,
    DismissalKind.STUMPED: 0.04,
    DismissalKind.RUN_OUT: 0.08,
}
SPIN_STUMPING_FACTOR = 2.5
PACE_STUMPING_FACTOR = 0.25


@dataclass(frozen=True, slots=True)
class ModelConfig:
    wide_rate: float = 0.032  # neutral wide probability per delivery
    no_ball_rate: float = 0.006
    max_illegal_rate: float = 0.08  # hard ceiling on wide + no-ball together
    max_consecutive_illegal: int = 2  # then the next ball is forced to be legal
    base_weights: Mapping[LegalOutcome, float] = field(default_factory=lambda: BASE_WEIGHTS)
    coefficients: Mapping[LegalOutcome, Mapping[str, float]] = field(
        default_factory=lambda: COEFFICIENTS
    )


DEFAULT_CONFIG = ModelConfig()


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def features(batter: Player, bowler: Player, ctx: DeliveryContext) -> dict[str, float]:
    pressure = 0.0
    if ctx.required_rate is not None:
        pressure = _clamp((ctx.required_rate - 8.5) / 4.0, -0.75, 1.5)
    return {
        "bat": (batter.batting - 50) / 50,
        "power": (batter.power - 50) / 50,
        "rotation": (batter.rotation - 50) / 50,
        "aggression": (batter.aggression - 50) / 50,
        "bowl": (bowler.bowling - 50) / 50,
        "wicket_taking": (bowler.wicket_taking - 50) / 50,
        "discipline": (bowler.discipline - 50) / 50,
        "new": max(0, 10 - ctx.batter_balls_faced) / 10,
        "wickets_lost": ctx.wickets_lost / 10,
        "pressure": pressure,
        "pitch": ctx.pitch,
        "powerplay": float(ctx.phase is Phase.POWERPLAY),
        "middle": float(ctx.phase is Phase.MIDDLE),
        "death": float(ctx.phase is Phase.DEATH),
        "free_hit": float(ctx.free_hit),
    }


def outcome_distribution(
    batter: Player,
    bowler: Player,
    ctx: DeliveryContext,
    config: ModelConfig = DEFAULT_CONFIG,
) -> Distribution:
    f = features(batter, bowler, ctx)
    weights: dict[LegalOutcome, float] = {}
    for outcome, base in config.base_weights.items():
        adjustment = sum(c * f[name] for name, c in config.coefficients[outcome].items())
        weights[outcome] = base * math.exp(
            _clamp(adjustment, -MAX_LOG_ADJUSTMENT, MAX_LOG_ADJUSTMENT)
        )
    if ctx.free_hit:
        # Only a run-out is possible on a free hit, which is a fraction of all wickets.
        weights[LegalOutcome.WICKET] *= DISMISSAL_BASE[DismissalKind.RUN_OUT]
    total = sum(weights.values())
    legal = {outcome: w / total for outcome, w in weights.items()}

    # Wide and no-ball rates fall as the bowler's discipline rises (50 = neutral).
    discipline_factor = _clamp(1.6 - 1.2 * bowler.discipline / 100, 0.5, 1.8)
    wide = config.wide_rate * discipline_factor
    no_ball = config.no_ball_rate * discipline_factor
    if wide + no_ball > config.max_illegal_rate:
        scale = config.max_illegal_rate / (wide + no_ball)
        wide, no_ball = wide * scale, no_ball * scale
    if ctx.consecutive_illegal >= config.max_consecutive_illegal:
        wide = no_ball = 0.0  # never an endless run of illegal balls
    return Distribution(wide, no_ball, legal)


def dismissal_weights(bowler: Player, *, free_hit: bool) -> dict[DismissalKind, float]:
    if free_hit:
        return {DismissalKind.RUN_OUT: 1.0}
    weights = dict(DISMISSAL_BASE)
    spin = bowler.style is not None and bowler.style.is_spin
    weights[DismissalKind.STUMPED] *= SPIN_STUMPING_FACTOR if spin else PACE_STUMPING_FACTOR
    return weights


def sample[K](weights: Mapping[K, float], rng: random.Random) -> K:
    """Pick a key with probability proportional to its weight (insertion order is stable)."""
    total = sum(weights.values())
    point = rng.random() * total
    running = 0.0
    last: K | None = None
    for key, weight in weights.items():
        running += weight
        last = key
        if point < running:
            return key
    assert last is not None
    return last
