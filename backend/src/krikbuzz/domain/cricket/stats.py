"""Scorecard projections. Every figure is derived here, from the state's counters.

Rates use legal deliveries, never the displayed overs: 75 legal balls display as "12.3" but
the divisor is 75 / 6 = 12.5 overs. Statistics that cannot be calculated yet (zero balls) are
``None`` rather than 0 or infinity.
"""

from dataclasses import dataclass

from krikbuzz.domain.cricket.deliveries import Delivery, DismissalKind
from krikbuzz.domain.cricket.state import (
    LEGAL_BALLS_PER_OVER,
    MAX_LEGAL_BALLS,
    BatterStatus,
    Extras,
    FallOfWicket,
    InningsState,
    MatchState,
    MatchStatus,
    OverSummary,
    Partnership,
    ResultType,
)


def overs_display(legal_balls: int) -> str:
    """Cricket notation: 75 legal balls -> '12.3'. Display only; never use it in arithmetic."""
    return f"{legal_balls // LEGAL_BALLS_PER_OVER}.{legal_balls % LEGAL_BALLS_PER_OVER}"


def runs_per_over(runs: int, legal_balls: int) -> float | None:
    """Run rate or economy: runs * 6 / legal balls, 2 decimals. None before the first ball."""
    if legal_balls <= 0:
        return None
    return round(runs * LEGAL_BALLS_PER_OVER / legal_balls, 2)


def strike_rate(runs: int, balls: int) -> float | None:
    if balls <= 0:
        return None
    return round(100 * runs / balls, 2)


@dataclass(frozen=True, slots=True)
class TeamStats:
    runs: int
    wickets: int
    overs: str
    legal_balls: int
    balls_remaining: int
    extras: Extras
    extras_total: int
    run_rate: float | None
    target: int | None
    runs_required: int | None
    required_run_rate: float | None
    fours: int
    sixes: int


def team_stats(inn: InningsState) -> TeamStats:
    remaining = MAX_LEGAL_BALLS - inn.legal_balls
    required = None if inn.target is None else max(inn.target - inn.runs, 0)  # never negative
    required_rate: float | None = None
    if required is not None and remaining > 0:
        required_rate = runs_per_over(required, remaining)
    return TeamStats(
        runs=inn.runs,
        wickets=inn.wickets,
        overs=overs_display(inn.legal_balls),
        legal_balls=inn.legal_balls,
        balls_remaining=remaining,
        extras=inn.extras,
        extras_total=inn.extras.total,
        run_rate=runs_per_over(inn.runs, inn.legal_balls),
        target=inn.target,
        runs_required=required,
        required_run_rate=required_rate,
        fours=sum(b.fours for b in inn.batters),
        sixes=sum(b.sixes for b in inn.batters),
    )


def player_name(state: MatchState, player_id: str) -> str:
    return state.setup.player(player_id).name


def dismissal_text(state: MatchState, innings: InningsState, player_id: str) -> str | None:
    line = innings.batter_line(player_id)
    d = line.dismissal
    if d is None:
        return None

    def name(pid: str) -> str:
        return player_name(state, pid)

    bowler = name(d.bowler_id) if d.bowler_id else ""
    match d.kind:
        case DismissalKind.BOWLED:
            return f"b {bowler}"
        case DismissalKind.LBW:
            return f"lbw b {bowler}"
        case DismissalKind.CAUGHT:
            if d.fielder_id == d.bowler_id:
                return f"c & b {bowler}"
            return f"c {name(d.fielder_id) if d.fielder_id else '?'} b {bowler}"
        case DismissalKind.STUMPED:
            return f"st {name(d.fielder_id) if d.fielder_id else '?'} b {bowler}"
        case DismissalKind.RUN_OUT:
            return f"run out ({name(d.fielder_id)})" if d.fielder_id else "run out"


@dataclass(frozen=True, slots=True)
class BattingRow:
    player_id: str
    name: str
    status: BatterStatus
    dismissal: str | None
    runs: int
    balls: int
    fours: int
    sixes: int
    strike_rate: float | None


def batting_card(state: MatchState, inn: InningsState) -> tuple[BattingRow, ...]:
    return tuple(
        BattingRow(
            b.player_id,
            player_name(state, b.player_id),
            b.status,
            dismissal_text(state, inn, b.player_id),
            b.runs,
            b.balls,
            b.fours,
            b.sixes,
            strike_rate(b.runs, b.balls),
        )
        for b in inn.batters
    )


@dataclass(frozen=True, slots=True)
class BowlingRow:
    player_id: str
    name: str
    overs: str
    legal_balls: int
    maidens: int
    runs: int
    wickets: int
    wides: int
    no_balls: int
    dot_balls: int
    economy: float | None


def bowling_card(state: MatchState, inn: InningsState) -> tuple[BowlingRow, ...]:
    return tuple(
        BowlingRow(
            b.player_id,
            player_name(state, b.player_id),
            overs_display(b.legal_balls),
            b.legal_balls,
            b.maidens,
            b.runs,
            b.wickets,
            b.wides,
            b.no_balls,
            b.dot_balls,
            runs_per_over(b.runs, b.legal_balls),
        )
        for b in inn.bowlers
    )


def fall_of_wickets(inn: InningsState) -> tuple[FallOfWicket, ...]:
    return inn.fall_of_wickets


def current_partnership(inn: InningsState) -> Partnership | None:
    return None if inn.ended is not None else inn.partnership


def over_by_over(inn: InningsState) -> tuple[OverSummary, ...]:
    """Completed overs, plus the shortened last over if the innings ended part-way through."""
    return inn.overs


def recent_deliveries(inn: InningsState, count: int = 12) -> tuple[Delivery, ...]:
    return inn.deliveries[-count:] if count > 0 else ()


def top_scorers(inn: InningsState) -> tuple[str, ...]:
    """Player ids with the highest score, including ties. Empty before anyone has batted."""
    batted = [b for b in inn.batters if b.balls > 0 or b.runs > 0]
    if not batted:
        return ()
    best = max(b.runs for b in batted)
    return tuple(b.player_id for b in batted if b.runs == best)


def best_bowling(inn: InningsState) -> tuple[str, ...]:
    """Most wickets, then fewest runs conceded; ties kept. Empty before anyone has bowled."""
    bowled = [b for b in inn.bowlers if b.legal_balls > 0 or b.wides > 0 or b.no_balls > 0]
    if not bowled:
        return ()
    best = min(bowled, key=lambda b: (-b.wickets, b.runs))
    return tuple(b.player_id for b in bowled if (b.wickets, b.runs) == (best.wickets, best.runs))


def result_text(state: MatchState) -> str | None:
    result = state.result
    if state.status is not MatchStatus.COMPLETED or result is None:
        return None
    if result.type is ResultType.TIE:
        return "Match tied"
    assert result.winner_id is not None and result.margin is not None
    winner = state.setup.team(result.winner_id).name
    if result.type is ResultType.WIN_BY_RUNS:
        unit = "run" if result.margin == 1 else "runs"
        return f"{winner} won by {result.margin} {unit}"
    unit = "wicket" if result.margin == 1 else "wickets"
    return f"{winner} won by {result.margin} {unit} ({result.balls_remaining} balls remaining)"
