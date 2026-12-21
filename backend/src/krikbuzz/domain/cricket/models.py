"""Players, teams and match setup.

Ratings are whole numbers from 1 to 100 where 50 is a typical T20 player. Bowling ratings
use 0 for "does not bowl" (the keeper and the front-line batters).
"""

from dataclasses import dataclass, field
from enum import StrEnum


class Role(StrEnum):
    BATTER = "batter"
    WICKETKEEPER = "wicketkeeper"
    ALL_ROUNDER = "all_rounder"
    BOWLER = "bowler"


class BowlingStyle(StrEnum):
    PACE = "pace"
    MEDIUM_PACE = "medium_pace"
    OFF_SPIN = "off_spin"
    LEG_SPIN = "leg_spin"
    LEFT_ARM_SPIN = "left_arm_spin"

    @property
    def is_spin(self) -> bool:
        return self in {BowlingStyle.OFF_SPIN, BowlingStyle.LEG_SPIN, BowlingStyle.LEFT_ARM_SPIN}


class TossDecision(StrEnum):
    BAT = "bat"
    BOWL = "bowl"


@dataclass(frozen=True, slots=True)
class Player:
    id: str
    name: str
    role: Role
    batting_position: int  # 1 = opens the innings, 11 = last man in
    # Batting ratings (1-100)
    batting: int  # overall ability: lowers wicket risk, raises scoring
    power: int  # power hitting: fours and sixes
    rotation: int  # ability to turn ones and twos
    aggression: int  # willingness to attack, which also adds risk
    # Bowling ratings (0 = does not bowl)
    bowling: int = 0  # overall ability: restricts scoring
    discipline: int = 0  # line and length: fewer wides, no-balls and loose balls
    wicket_taking: int = 0  # strike ability
    style: BowlingStyle | None = None

    @property
    def can_bowl(self) -> bool:
        return self.bowling > 0


@dataclass(frozen=True)
class Team:
    id: str
    name: str
    code: str
    players: tuple[Player, ...]
    _by_id: dict[str, Player] = field(init=False, repr=False, compare=False, hash=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_id", {p.id: p for p in self.players})

    def player(self, player_id: str) -> Player:
        return self._by_id[player_id]

    def has_player(self, player_id: str) -> bool:
        return player_id in self._by_id

    @property
    def batting_order(self) -> tuple[str, ...]:
        return tuple(p.id for p in sorted(self.players, key=lambda p: p.batting_position))

    @property
    def bowler_ids(self) -> tuple[str, ...]:
        """Players allowed to bowl, in batting order."""
        return tuple(pid for pid in self.batting_order if self._by_id[pid].can_bowl)

    @property
    def keeper_id(self) -> str:
        return next(p.id for p in self.players if p.role is Role.WICKETKEEPER)


@dataclass(frozen=True)
class MatchSetup:
    """Everything fixed before the first ball. `seed` drives simulation only, never the rules."""

    cycle_no: int
    team_a: Team
    team_b: Team
    toss_winner_id: str
    toss_decision: TossDecision
    seed: int
    _teams: dict[str, Team] = field(init=False, repr=False, compare=False, hash=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "_teams", {self.team_a.id: self.team_a, self.team_b.id: self.team_b}
        )

    def team(self, team_id: str) -> Team:
        return self._teams[team_id]

    def other_team(self, team_id: str) -> Team:
        return self.team_b if team_id == self.team_a.id else self.team_a

    @property
    def batting_first(self) -> Team:
        winner = self.team(self.toss_winner_id)
        return winner if self.toss_decision is TossDecision.BAT else self.other_team(winner.id)

    @property
    def bowling_first(self) -> Team:
        return self.other_team(self.batting_first.id)

    def player(self, player_id: str) -> Player:
        for team in (self.team_a, self.team_b):
            if team.has_player(player_id):
                return team.player(player_id)
        raise KeyError(player_id)
