"""Allowlisted Ask the Match intent enum, pure-stdlib dataclass, and JSON schema."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal


class AskIntent(StrEnum):
    CURRENT_SCORE = "current_score"
    RUN_RATE_CURRENT = "run_rate_current"
    RUN_RATE_REQUIRED = "run_rate_required"
    RUNS_REQUIRED = "runs_required"
    BALLS_REMAINING = "balls_remaining"
    WICKETS_REMAINING = "wickets_remaining"
    TARGET = "target"
    TOP_SCORER = "top_scorer"
    TOP_WICKET_TAKER = "top_wicket_taker"
    BEST_BOWLING = "best_bowling"
    BATTER_STATS = "batter_stats"
    BOWLER_STATS = "bowler_stats"
    HIGHEST_STRIKE_RATE = "highest_strike_rate"
    MOST_SIXES = "most_sixes"
    MOST_FOURS = "most_fours"
    BOUNDARIES = "boundaries"
    EXTRAS = "extras"
    FALL_OF_WICKETS = "fall_of_wickets"
    LAST_WICKET = "last_wicket"
    LAST_BALL = "last_ball"
    LAST_OVER = "last_over"
    CURRENT_OVER = "current_over"
    OVER_RUNS = "over_runs"
    RECENT_OVERS_RUNS = "recent_overs_runs"
    BEST_OVER = "best_over"
    POWERPLAY_STATS = "powerplay_stats"
    PARTNERSHIP_CURRENT = "partnership_current"
    PARTNERSHIP_HIGHEST = "partnership_highest"
    CURRENT_PLAYERS = "current_players"
    TOSS = "toss"
    MATCH_STATUS = "match_status"
    PROJECTED_SCORE = "projected_score"
    COMPARE_BATTERS = "compare_batters"
    COMPARE_BOWLERS = "compare_bowlers"
    TOP_CONTRIBUTOR_PCT = "top_contributor_pct"
    UNSUPPORTED = "unsupported"


SUPPORTED_INTENTS: tuple[AskIntent, ...] = tuple(
    i for i in AskIntent if i is not AskIntent.UNSUPPORTED
)

EXAMPLE_QUESTIONS: tuple[str, ...] = (
    "Who is the top scorer?",
    "What is the current run rate?",
    "How many runs came in the last over?",
    "What is the current partnership?",
)

InningsScope = Literal["current", "1", "2", "match"]
ExtraKind = Literal["all", "wides", "no_balls", "byes", "leg_byes"]
BoundaryKind = Literal["all", "fours", "sixes"]
CycleScope = Literal["current", "previous"]
UnsupportedReason = Literal[
    "none",
    "external_or_real_world",
    "future_prediction",
    "opinion_or_subjective",
    "unavailable_metric",
    "prompt_injection",
    "earlier_cycle",
    "off_topic",
    "ambiguous_innings",
]

_VALID_INNINGS = frozenset({"current", "1", "2", "match"})
_VALID_CYCLES = frozenset({"current", "previous"})
_VALID_EXTRAS = frozenset({"all", "wides", "no_balls", "byes", "leg_byes"})
_VALID_BOUNDARIES = frozenset({"all", "fours", "sixes"})
_VALID_REASONS = frozenset(
    {
        "none",
        "external_or_real_world",
        "future_prediction",
        "opinion_or_subjective",
        "unavailable_metric",
        "prompt_injection",
        "earlier_cycle",
        "off_topic",
        "ambiguous_innings",
    }
)
_ALLOWED_KEYS = frozenset(
    {
        "intent",
        "innings",
        "cycle",
        "player",
        "compare_player",
        "team",
        "over_no",
        "over_count",
        "extra_kind",
        "boundary_kind",
        "premise_runs",
        "premise_wickets",
        "unsupported_reason",
    }
)


@dataclass(frozen=True, slots=True)
class ParsedIntent:
    """Strict allowlisted output produced by LLM intent classification or keyword fallback."""

    intent: AskIntent
    innings: InningsScope = "current"
    cycle: CycleScope = "current"
    player: str | None = None
    compare_player: str | None = None
    team: str | None = None
    over_no: int | None = None
    over_count: int | None = None
    extra_kind: ExtraKind = "all"
    boundary_kind: BoundaryKind = "all"
    premise_runs: int | None = None
    premise_wickets: int | None = None
    unsupported_reason: UnsupportedReason = "none"


INTENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": [i.value for i in AskIntent]},
        "innings": {"type": "string", "enum": ["current", "1", "2", "match"]},
        "cycle": {"type": "string", "enum": ["current", "previous"]},
        "player": {"type": ["string", "null"]},
        "compare_player": {"type": ["string", "null"]},
        "team": {"type": ["string", "null"]},
        "over_no": {"type": ["integer", "null"]},
        "over_count": {"type": ["integer", "null"]},
        "extra_kind": {
            "type": "string",
            "enum": ["all", "wides", "no_balls", "byes", "leg_byes"],
        },
        "boundary_kind": {"type": "string", "enum": ["all", "fours", "sixes"]},
        "premise_runs": {"type": ["integer", "null"]},
        "premise_wickets": {"type": ["integer", "null"]},
        "unsupported_reason": {
            "type": "string",
            "enum": sorted(_VALID_REASONS),
        },
    },
    "required": [
        "intent",
        "innings",
        "cycle",
        "player",
        "compare_player",
        "team",
        "over_no",
        "over_count",
        "extra_kind",
        "boundary_kind",
        "premise_runs",
        "premise_wickets",
        "unsupported_reason",
    ],
    "additionalProperties": False,
}


def _opt_str(value: Any, *, field: str, max_len: int = 80) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > max_len:
        raise ValueError(f"invalid {field}")
    return value


def _opt_int(value: Any, *, field: str, low: int, high: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not (low <= value <= high):
        raise ValueError(f"invalid {field}")
    return value


def validate_parsed_intent(raw: dict[str, Any]) -> ParsedIntent:
    """Validate untrusted LLM JSON against the strict allowlisted ParsedIntent contract."""
    if not isinstance(raw, dict):
        raise ValueError("intent payload must be an object")
    extra_keys = set(raw.keys()) - _ALLOWED_KEYS
    if extra_keys:
        raise ValueError(f"unexpected keys: {sorted(extra_keys)}")

    raw_intent = raw.get("intent")
    if not isinstance(raw_intent, str):
        raise ValueError("intent must be a string")
    intent = AskIntent(raw_intent)
    innings = raw.get("innings", "current")
    if innings not in _VALID_INNINGS:
        raise ValueError("invalid innings")
    cycle = raw.get("cycle", "current")
    if cycle not in _VALID_CYCLES:
        raise ValueError("invalid cycle")
    extra_kind = raw.get("extra_kind", "all")
    if extra_kind not in _VALID_EXTRAS:
        raise ValueError("invalid extra_kind")
    boundary_kind = raw.get("boundary_kind", "all")
    if boundary_kind not in _VALID_BOUNDARIES:
        raise ValueError("invalid boundary_kind")
    reason = raw.get("unsupported_reason", "none")
    if reason not in _VALID_REASONS:
        raise ValueError("invalid unsupported_reason")

    return ParsedIntent(
        intent=intent,
        innings=innings,
        cycle=cycle,
        player=_opt_str(raw.get("player"), field="player"),
        compare_player=_opt_str(raw.get("compare_player"), field="compare_player"),
        team=_opt_str(raw.get("team"), field="team"),
        over_no=_opt_int(raw.get("over_no"), field="over_no", low=1, high=20),
        over_count=_opt_int(raw.get("over_count"), field="over_count", low=1, high=20),
        extra_kind=extra_kind,
        boundary_kind=boundary_kind,
        premise_runs=_opt_int(raw.get("premise_runs"), field="premise_runs", low=0, high=500),
        premise_wickets=_opt_int(
            raw.get("premise_wickets"), field="premise_wickets", low=0, high=10
        ),
        unsupported_reason=reason,
    )
