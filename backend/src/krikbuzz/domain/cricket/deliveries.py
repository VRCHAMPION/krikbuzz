"""One ball: the outcome that is fed to the engine, the rules it must satisfy, and the record.

Runs are tracked separately because they behave differently:

* ``bat_runs``       credited to the striker (and charged to the bowler)
* ``extra_runs``     wide runs / no-ball penalty / byes / leg-byes (see ``extra``)
* ``physical_runs``  runs the batters actually ran; only these can change the strike
* ``boundary``       4 or 6 when the ball reached the rope (no physical runs are run)

Simplifications (see also the dismissal table below):

* Bye and leg-bye cannot happen on a no-ball.
* A run-out is only recorded after 0 or 1 completed runs.
* No overthrows, short runs or penalty runs.
"""

from dataclasses import dataclass, replace
from enum import StrEnum

from krikbuzz.domain.cricket.errors import InvalidDelivery


class Extra(StrEnum):
    NONE = "none"
    WIDE = "wide"
    NO_BALL = "no_ball"
    BYE = "bye"
    LEG_BYE = "leg_bye"


class DismissalKind(StrEnum):
    BOWLED = "bowled"
    CAUGHT = "caught"
    LBW = "lbw"
    STUMPED = "stumped"
    RUN_OUT = "run_out"


class BatterEnd(StrEnum):
    STRIKER = "striker"
    NON_STRIKER = "non_striker"


class EndReason(StrEnum):
    ALL_OUT = "all_out"
    OVERS_COMPLETE = "overs_complete"
    TARGET_REACHED = "target_reached"


BAT_RUN_VALUES = (0, 1, 2, 3, 4, 6)
RUN_VALUES = (1, 2, 3)  # runs that are physically run (the others are boundaries or dots)


def resolve_extra(*, wide: bool, no_ball: bool) -> Extra:
    """A ball that is both wide and a no-ball is scored as a no-ball (Law 21 takes precedence)."""
    if no_ball:
        return Extra.NO_BALL
    return Extra.WIDE if wide else Extra.NONE


@dataclass(frozen=True, slots=True)
class Wicket:
    kind: DismissalKind
    dismissed: BatterEnd = BatterEnd.STRIKER
    fielder_id: str | None = None  # catcher, keeper (stumped) or fielder at the stumps (run-out)

    @property
    def credited_to_bowler(self) -> bool:
        return self.kind is not DismissalKind.RUN_OUT


def _bat_fields(bat_runs: int) -> tuple[int, int | None]:
    """(physical runs, boundary) for runs hit off the bat."""
    if bat_runs not in BAT_RUN_VALUES:
        raise InvalidDelivery(f"bat runs must be one of {BAT_RUN_VALUES}, got {bat_runs}")
    if bat_runs in RUN_VALUES:
        return bat_runs, None
    return 0, (bat_runs if bat_runs in (4, 6) else None)


@dataclass(frozen=True, slots=True)
class DeliveryOutcome:
    """What happened on a ball, independent of who was involved."""

    extra: Extra = Extra.NONE
    bat_runs: int = 0
    extra_runs: int = 0
    physical_runs: int = 0
    boundary: int | None = None
    wicket: Wicket | None = None

    # --- constructors for the supported combinations ---------------------------------------

    @classmethod
    def dot(cls) -> DeliveryOutcome:
        return cls()

    @classmethod
    def hit(cls, bat_runs: int) -> DeliveryOutcome:
        """Runs off the bat on a legal ball: 0, 1, 2, 3, 4 or 6."""
        physical, boundary = _bat_fields(bat_runs)
        return cls(bat_runs=bat_runs, physical_runs=physical, boundary=boundary)

    @classmethod
    def wide(cls, runs_run: int = 0) -> DeliveryOutcome:
        """A wide: 1 penalty run plus ``runs_run`` (0-3) physically run."""
        return cls(Extra.WIDE, extra_runs=1 + runs_run, physical_runs=runs_run)

    @classmethod
    def wide_boundary(cls) -> DeliveryOutcome:
        """A wide that reaches the boundary: 1 penalty run plus 4."""
        return cls(Extra.WIDE, extra_runs=5, boundary=4)

    @classmethod
    def no_ball(cls, bat_runs: int = 0) -> DeliveryOutcome:
        """A no-ball: 1 penalty run plus whatever the batter scores."""
        physical, boundary = _bat_fields(bat_runs)
        return cls(
            Extra.NO_BALL,
            bat_runs=bat_runs,
            extra_runs=1,
            physical_runs=physical,
            boundary=boundary,
        )

    @classmethod
    def bye(cls, runs: int = 1) -> DeliveryOutcome:
        return cls._leg_side_extra(Extra.BYE, runs)

    @classmethod
    def leg_bye(cls, runs: int = 1) -> DeliveryOutcome:
        return cls._leg_side_extra(Extra.LEG_BYE, runs)

    @classmethod
    def _leg_side_extra(cls, extra: Extra, runs: int) -> DeliveryOutcome:
        if runs == 4:
            return cls(extra, extra_runs=4, boundary=4)
        return cls(extra, extra_runs=runs, physical_runs=runs)

    def with_wicket(self, wicket: Wicket) -> DeliveryOutcome:
        return replace(self, wicket=wicket)

    # --- derived facts ----------------------------------------------------------------------

    @property
    def total_runs(self) -> int:
        return self.bat_runs + self.extra_runs

    @property
    def is_legal(self) -> bool:
        return self.extra not in (Extra.WIDE, Extra.NO_BALL)

    @property
    def faced_by_striker(self) -> bool:
        """A ball counts against the striker unless it is a wide."""
        return self.extra is not Extra.WIDE

    @property
    def bowler_runs(self) -> int:
        """Runs charged to the bowler: everything except byes and leg-byes."""
        return self.total_runs if self.extra not in (Extra.BYE, Extra.LEG_BYE) else self.bat_runs

    @property
    def is_bat_boundary(self) -> bool:
        return self.boundary is not None and self.boundary == self.bat_runs


# --- dismissal rules ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DismissalRule:
    legal: bool
    wide: bool
    no_ball: bool
    free_hit: bool


# Where each dismissal may occur, following the Laws: a batter cannot be bowled, caught or
# given LBW off a wide or a no-ball; stumping is possible off a wide but not a no-ball; a
# run-out is possible everywhere. On a free hit only a run-out is possible. The simulator
# generates a narrower subset (wickets on legal balls, plus run-outs on a free hit).
DISMISSAL_RULES: dict[DismissalKind, DismissalRule] = {
    DismissalKind.BOWLED: DismissalRule(legal=True, wide=False, no_ball=False, free_hit=False),
    DismissalKind.CAUGHT: DismissalRule(legal=True, wide=False, no_ball=False, free_hit=False),
    DismissalKind.LBW: DismissalRule(legal=True, wide=False, no_ball=False, free_hit=False),
    DismissalKind.STUMPED: DismissalRule(legal=True, wide=True, no_ball=False, free_hit=False),
    DismissalKind.RUN_OUT: DismissalRule(legal=True, wide=True, no_ball=True, free_hit=True),
}


def dismissal_allowed(kind: DismissalKind, extra: Extra, *, free_hit: bool) -> bool:
    rule = DISMISSAL_RULES[kind]
    if extra is Extra.WIDE:
        allowed = rule.wide
    elif extra is Extra.NO_BALL:
        allowed = rule.no_ball
    else:
        allowed = rule.legal
    return allowed and (rule.free_hit or not free_hit)


def outcome_problems(outcome: DeliveryOutcome, *, free_hit: bool = False) -> list[str]:
    """Every rule the outcome breaks (empty list = valid). Pure: needs no match state."""
    o = outcome
    problems: list[str] = []
    if o.bat_runs not in BAT_RUN_VALUES:
        problems.append(f"bat runs {o.bat_runs} is not one of {BAT_RUN_VALUES}")
    if o.boundary not in (None, 4, 6):
        problems.append(f"boundary must be 4 or 6, got {o.boundary}")
    if o.physical_runs < 0 or o.extra_runs < 0:
        problems.append("runs cannot be negative")

    if o.extra is Extra.WIDE:
        if o.bat_runs != 0:
            problems.append("a wide cannot have runs off the bat")
        if o.boundary == 4:
            if o.extra_runs != 5 or o.physical_runs != 0:
                problems.append("a wide boundary is 1 penalty + 4 runs and none are run")
        elif o.boundary is None:
            if not 1 <= o.extra_runs <= 4 or o.physical_runs != o.extra_runs - 1:
                problems.append("a wide is 1 penalty run plus 0-3 physically run")
        else:
            problems.append("a wide cannot be a six")
    elif o.extra in (Extra.BYE, Extra.LEG_BYE):
        if o.bat_runs != 0:
            problems.append("byes and leg-byes cannot have runs off the bat")
        if o.boundary == 4:
            if o.extra_runs != 4 or o.physical_runs != 0:
                problems.append("a bye boundary is 4 runs and none are run")
        elif o.boundary is None:
            if not 1 <= o.extra_runs <= 3 or o.physical_runs != o.extra_runs:
                problems.append("byes and leg-byes are 1-3 runs, all physically run")
        else:
            problems.append("byes and leg-byes cannot be a six")
    else:  # legal ball or no-ball: runs come off the bat
        expected_extra = 1 if o.extra is Extra.NO_BALL else 0
        if o.extra_runs != expected_extra:
            problems.append("a no-ball carries exactly 1 penalty run; a legal ball carries none")
        if o.bat_runs in BAT_RUN_VALUES:
            physical, boundary = _bat_fields(o.bat_runs)
            if o.physical_runs != physical or o.boundary != boundary:
                problems.append("physical runs and boundary must match the runs off the bat")

    if o.wicket is not None:
        w = o.wicket
        if not dismissal_allowed(w.kind, o.extra, free_hit=free_hit):
            where = "a free hit" if free_hit else f"a {o.extra.value} delivery"
            problems.append(f"{w.kind.value} is not possible on {where}")
        if w.kind is DismissalKind.RUN_OUT:
            if o.physical_runs > 1:
                problems.append("a run-out is only supported after 0 or 1 completed runs")
            if o.boundary is not None:
                problems.append("a run-out cannot happen on a boundary")
        else:
            if w.dismissed is not BatterEnd.STRIKER:
                problems.append(f"only the striker can be {w.kind.value}")
            if o.extra in (Extra.BYE, Extra.LEG_BYE):
                problems.append(f"{w.kind.value} cannot be combined with byes or leg-byes")
            if o.bat_runs or o.physical_runs or o.boundary is not None:
                problems.append(
                    f"no runs can be scored off a ball on which the batter is {w.kind.value}"
                )
    return problems


def validate_outcome(outcome: DeliveryOutcome, *, free_hit: bool = False) -> None:
    problems = outcome_problems(outcome, free_hit=free_hit)
    if problems:
        raise InvalidDelivery("; ".join(problems))


# --- chronology of a winning delivery -----------------------------------------------------------
#
# Within one ball, things happen in this order: the wide / no-ball penalty is awarded, then the
# batters score (a boundary allowance in one go, or runs completed one at a time), and only
# after that can a dismissal such as a run-out or stumping occur. The chase ends the moment the
# target is reached, so nothing that comes later in the same ball can count. Two exceptions
# are deliberate: a boundary is credited in full (a four or six is never trimmed), and a wide
# that reaches the boundary is one 5-run award rather than a penalty followed by a boundary.
# Source: the principle that no run or event after the winning run counts (MCC Laws, Law 16);
# the law text itself could not be fetched here, so this follows the widely applied reading.


@dataclass(frozen=True, slots=True)
class ScoreStep:
    kind: str  # "penalty", "run" or "boundary"
    runs: int


def scoring_steps(outcome: DeliveryOutcome) -> tuple[ScoreStep, ...]:
    """The scoring events of a delivery in the order they happen (dismissals come after)."""
    o = outcome
    if o.extra is Extra.WIDE and o.boundary == 4:
        return (ScoreStep("boundary", 5),)
    steps: list[ScoreStep] = []
    if o.extra in (Extra.WIDE, Extra.NO_BALL):
        steps.append(ScoreStep("penalty", 1))
    if o.boundary is not None:
        steps.append(ScoreStep("boundary", o.bat_runs if o.bat_runs else o.extra_runs))
    else:
        steps.extend(ScoreStep("run", 1) for _ in range(o.physical_runs))
    return tuple(steps)


def _winning_step(outcome: DeliveryOutcome, runs_needed: int) -> int | None:
    total = 0
    for index, step in enumerate(scoring_steps(outcome)):
        total += step.runs
        if total >= runs_needed:
            return index
    return None


def chronology_problems(outcome: DeliveryOutcome, runs_needed: int | None) -> list[str]:
    """Problems caused by events that would happen after the chase was already won."""
    if runs_needed is None:
        return []
    win = _winning_step(outcome, runs_needed)
    if win is None:
        return []
    steps = scoring_steps(outcome)
    problems: list[str] = []
    if win < len(steps) - 1:
        problems.append(
            f"the target is reached by the {steps[win].kind}, so the later scoring in this "
            "delivery cannot count"
        )
    if outcome.wicket is not None:
        problems.append("a dismissal after the winning run cannot count: the match is already over")
    return problems


def truncate_at_win(outcome: DeliveryOutcome, runs_needed: int | None) -> DeliveryOutcome:
    """The part of an outcome that legally happened before a chase ended (used by the simulator)."""
    if runs_needed is None:
        return outcome
    win = _winning_step(outcome, runs_needed)
    if win is None:
        return outcome
    kept = scoring_steps(outcome)[: win + 1]
    runs = sum(1 for s in kept if s.kind == "run")
    boundary = any(s.kind == "boundary" for s in kept)
    match outcome.extra:
        case Extra.WIDE:
            return DeliveryOutcome.wide_boundary() if boundary else DeliveryOutcome.wide(runs)
        case Extra.NO_BALL:
            return DeliveryOutcome.no_ball(outcome.bat_runs if boundary else runs)
        case Extra.BYE:
            return DeliveryOutcome.bye(4 if boundary else runs)
        case Extra.LEG_BYE:
            return DeliveryOutcome.leg_bye(4 if boundary else runs)
        case Extra.NONE:
            return DeliveryOutcome.hit(outcome.bat_runs if boundary else runs)


# --- the recorded delivery ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Delivery:
    """A delivery as applied to a match. Identity is (innings, over_no, ball_in_over).

    This is *cricket* identity. The public WebSocket sequence number is allocated later, by
    the persistence layer, and never appears here.
    """

    innings: int
    over_no: int  # 1-based
    ball_in_over: int  # counts every attempt in the over, including wides and no-balls
    legal_in_over: int  # legal balls completed in the over after this delivery (0-6)
    legal_in_innings: int  # legal balls completed in the innings after this delivery
    label: str  # "12.3" or "12.3 Wd"
    batting_team_id: str
    striker_id: str
    non_striker_id: str
    bowler_id: str
    outcome: DeliveryOutcome
    is_free_hit: bool
    dismissed_id: str | None
    runs_before: int
    wickets_before: int
    runs_after: int
    wickets_after: int
    striker_after_id: str | None  # batters at the crease once the ball is complete
    non_striker_after_id: str | None
    innings_end: EndReason | None = None

    @property
    def total_runs(self) -> int:
        return self.outcome.total_runs

    @property
    def is_legal(self) -> bool:
        return self.outcome.is_legal
