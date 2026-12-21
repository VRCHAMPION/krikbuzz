"""Small builders shared by the cricket tests. Tests inject outcomes directly: no randomness."""

from collections.abc import Sequence
from dataclasses import replace

from krikbuzz.domain.cricket.bowling import legal_bowler_choices
from krikbuzz.domain.cricket.deliveries import (
    BatterEnd,
    DeliveryOutcome,
    DismissalKind,
    Wicket,
)
from krikbuzz.domain.cricket.engine import apply_delivery, assign_bowler, start_match
from krikbuzz.domain.cricket.events import StepResult
from krikbuzz.domain.cricket.models import MatchSetup, Player, Team, TossDecision
from krikbuzz.domain.cricket.state import InningsState, MatchState
from krikbuzz.domain.cricket.teams import default_teams

DOT = DeliveryOutcome.dot()


def make_match(first: str = "mon", seed: int = 1, cycle: int = 1) -> MatchState:
    """A fresh match in which `first` ("mon" or "fal") wins the toss and bats."""
    team_a, team_b = default_teams()
    return start_match(MatchSetup(cycle, team_a, team_b, first, TossDecision.BAT, seed)).state


def bowled() -> DeliveryOutcome:
    return DOT.with_wicket(Wicket(DismissalKind.BOWLED))


def caught(fielder_id: str) -> DeliveryOutcome:
    return DOT.with_wicket(Wicket(DismissalKind.CAUGHT, fielder_id=fielder_id))


def run_out(
    runs: int = 0, end: BatterEnd = BatterEnd.STRIKER, fielder_id: str = "fal-03"
) -> DeliveryOutcome:
    return DeliveryOutcome.hit(runs).with_wicket(Wicket(DismissalKind.RUN_OUT, end, fielder_id))


def step(state: MatchState, outcome: DeliveryOutcome, bowler: str | None = None) -> StepResult:
    """Apply one outcome, assigning the first legal bowler if an over is starting."""
    if state.needs_bowler:
        state = assign_bowler(state, bowler or legal_bowler_choices(state)[0])
    return apply_delivery(state, outcome)


def play(state: MatchState, *outcomes: DeliveryOutcome) -> MatchState:
    for outcome in outcomes:
        state = step(state, outcome).state
    return state


def inn(state: MatchState) -> InningsState:
    return state.current_innings


def bowl_overs(
    state: MatchState, bowlers: Sequence[str], outcome: DeliveryOutcome = DOT
) -> MatchState:
    """Each listed bowler bowls one full over of `outcome`."""
    for bowler in bowlers:
        state = assign_bowler(state, bowler)
        for _ in range(6):
            state = apply_delivery(state, outcome).state
    return state


def finish_first_innings(state: MatchState, *scoring: DeliveryOutcome) -> MatchState:
    """Play `scoring` deliveries, then lose every wicket. Returns the state at the innings break."""
    state = play(state, *scoring)
    while len(state.innings) == 1:
        state = step(state, bowled()).state
    return state


def finish_innings(state: MatchState) -> MatchState:
    """Bowl out the current innings."""
    number = len(state.innings)
    while state.current_innings.ended is None and len(state.innings) == number:
        state = step(state, bowled()).state
    return state


def edit_player(team: Team, player_id: str, **changes: object) -> Team:
    players = tuple(replace(p, **changes) if p.id == player_id else p for p in team.players)  # type: ignore[arg-type]
    return replace(team, players=players)


def non_bowler(player: Player) -> Player:
    return replace(player, bowling=0, discipline=0, wicket_taking=0, style=None)
