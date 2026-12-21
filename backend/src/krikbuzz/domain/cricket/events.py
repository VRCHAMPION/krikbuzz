"""Domain events returned by the engine alongside each new state.

A single delivery can produce several events (for example the final ball of an innings can
complete an over, take a wicket, end the innings and end the match), always in this order:
DeliveryApplied, WicketFallen, OverCompleted, InningsCompleted, MatchCompleted.
"""

from dataclasses import dataclass

from krikbuzz.domain.cricket.deliveries import Delivery, DismissalKind, EndReason
from krikbuzz.domain.cricket.models import TossDecision
from krikbuzz.domain.cricket.state import MatchResult, MatchState


@dataclass(frozen=True, slots=True)
class NewMatchInitialized:
    cycle_no: int
    team_ids: tuple[str, str]
    toss_winner_id: str
    toss_decision: TossDecision
    batting_first_id: str


@dataclass(frozen=True, slots=True)
class DeliveryApplied:
    delivery: Delivery


@dataclass(frozen=True, slots=True)
class WicketFallen:
    innings: int
    wicket_no: int
    batter_id: str
    kind: DismissalKind
    bowler_id: str | None  # only when credited to the bowler
    fielder_id: str | None
    team_runs: int
    legal_balls: int


@dataclass(frozen=True, slots=True)
class OverCompleted:
    innings: int
    over_no: int
    bowler_id: str
    runs: int  # all runs added to the team total in the over, extras included
    wickets: int
    legal_balls: int
    maiden: bool
    complete: bool  # False when the innings ended before the sixth legal ball


@dataclass(frozen=True, slots=True)
class InningsCompleted:
    innings: int
    reason: EndReason
    runs: int
    wickets: int
    legal_balls: int
    target: int | None  # the chase target, set when the first innings completes


@dataclass(frozen=True, slots=True)
class MatchCompleted:
    result: MatchResult


type Event = (
    NewMatchInitialized
    | DeliveryApplied
    | WicketFallen
    | OverCompleted
    | InningsCompleted
    | MatchCompleted
)


@dataclass(frozen=True, slots=True)
class StepResult:
    """A new state plus the events that led to it."""

    state: MatchState
    events: tuple[Event, ...]
    delivery: Delivery | None = None  # the recorded delivery, when the step applied one
