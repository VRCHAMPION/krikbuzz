"""Match state: immutable dataclasses that fully describe a T20 match at one moment.

States are never mutated; the engine returns new ones. ``to_dict``/``from_dict`` give a
stable JSON-safe form for persistence and restart recovery.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from krikbuzz.domain.cricket.deliveries import Delivery, DismissalKind, EndReason
from krikbuzz.domain.cricket.errors import IllegalState
from krikbuzz.domain.cricket.models import MatchSetup
from krikbuzz.domain.cricket.serialization import from_data, to_data

SCHEMA_VERSION = 1
LEGAL_BALLS_PER_OVER = 6
MAX_OVERS = 20
MAX_LEGAL_BALLS = LEGAL_BALLS_PER_OVER * MAX_OVERS
MAX_WICKETS = 10
MAX_BOWLER_OVERS = 4


class BatterStatus(StrEnum):
    YET_TO_BAT = "yet_to_bat"
    AT_CREASE = "at_crease"
    OUT = "out"
    NOT_OUT = "not_out"


class MatchStatus(StrEnum):
    LIVE = "live"
    COMPLETED = "completed"


class ResultType(StrEnum):
    WIN_BY_RUNS = "win_by_runs"
    WIN_BY_WICKETS = "win_by_wickets"
    TIE = "tie"


@dataclass(frozen=True, slots=True)
class Extras:
    wides: int = 0  # every run scored off wides, penalty included
    no_balls: int = 0  # the 1-run penalties (runs off the bat go to the batter)
    byes: int = 0
    leg_byes: int = 0

    @property
    def total(self) -> int:
        return self.wides + self.no_balls + self.byes + self.leg_byes


@dataclass(frozen=True, slots=True)
class Dismissal:
    kind: DismissalKind
    bowler_id: str | None  # set only when the wicket is credited to the bowler
    fielder_id: str | None


@dataclass(frozen=True, slots=True)
class BatterLine:
    player_id: str
    runs: int = 0
    balls: int = 0
    fours: int = 0
    sixes: int = 0
    status: BatterStatus = BatterStatus.YET_TO_BAT
    dismissal: Dismissal | None = None


@dataclass(frozen=True, slots=True)
class BowlerLine:
    player_id: str
    legal_balls: int = 0
    runs: int = 0  # charged to the bowler: bat runs, wides and no-ball penalties
    wickets: int = 0
    wides: int = 0
    no_balls: int = 0
    maidens: int = 0
    dot_balls: int = 0


@dataclass(frozen=True, slots=True)
class FallOfWicket:
    wicket_no: int
    team_runs: int
    legal_balls: int
    batter_id: str
    partnership_runs: int


@dataclass(frozen=True, slots=True)
class Partnership:
    batter_ids: tuple[str, ...]  # two players, or one when the innings ended all out
    runs: int = 0  # team runs scored during the partnership, extras included
    balls: int = 0  # legal balls faced during the partnership


@dataclass(frozen=True, slots=True)
class OverSummary:
    over_no: int
    bowler_id: str
    runs: int  # every run added to the team total during the over (what predictions use)
    bowler_runs: int
    wickets: int
    legal_balls: int
    attempts: int
    maiden: bool
    complete: bool  # False when the innings ended part-way through the over


@dataclass(frozen=True, slots=True)
class MatchResult:
    type: ResultType
    winner_id: str | None
    margin: int | None  # runs, or wickets in hand
    balls_remaining: int | None


@dataclass(frozen=True, slots=True)
class InningsState:
    number: int
    batting_team_id: str
    bowling_team_id: str
    batting_order: tuple[str, ...]
    batters: tuple[BatterLine, ...]  # same order as batting_order
    bowlers: tuple[BowlerLine, ...]  # in order of first bowling spell
    striker_id: str | None
    non_striker_id: str | None
    current_bowler_id: str | None  # None between overs until the next bowler is assigned
    last_over_bowler_id: str | None
    next_batter_index: int
    runs: int
    wickets: int
    legal_balls: int
    attempts: int  # every delivery, including wides and no-balls
    extras: Extras
    over_no: int  # the over in progress (1-based)
    over_attempts: int
    over_legal: int
    over_runs: int
    over_bowler_runs: int
    over_wickets: int
    free_hit_next: bool
    partnership: Partnership
    fall_of_wickets: tuple[FallOfWicket, ...]
    overs: tuple[OverSummary, ...]
    deliveries: tuple[Delivery, ...]
    target: int | None = None
    ended: EndReason | None = None

    def batter_line(self, player_id: str) -> BatterLine:
        return self.batters[self.batting_order.index(player_id)]

    def bowler_line(self, player_id: str) -> BowlerLine | None:
        return next((b for b in self.bowlers if b.player_id == player_id), None)


@dataclass(frozen=True, slots=True)
class MatchState:
    setup: MatchSetup
    innings: tuple[InningsState, ...]  # one while the first innings is on, then two
    status: MatchStatus
    result: MatchResult | None
    delivery_count: int  # attempts so far in the match; indexes the simulation's random stream

    @property
    def cycle_no(self) -> int:
        return self.setup.cycle_no

    @property
    def current_innings(self) -> InningsState:
        return self.innings[-1]

    @property
    def needs_bowler(self) -> bool:
        inn = self.current_innings
        return (
            self.status is MatchStatus.LIVE and inn.ended is None and inn.current_bowler_id is None
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = to_data(self)
        return {"schema_version": SCHEMA_VERSION, **data}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MatchState:
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise IllegalState(f"unsupported match state schema version: {version!r}")
        body = {k: v for k, v in data.items() if k != "schema_version"}
        state: MatchState = from_data(cls, body)
        return state
