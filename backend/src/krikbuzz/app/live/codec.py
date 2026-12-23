"""Persisting the recoverable cricket state of the current match cycle.

The engine keeps every delivery of an innings inside its state, which would make each saved
row grow with the match. The stored form therefore drops the fixed setup (rebuilt
deterministically from the stream's root seed) and keeps only the most recent deliveries: the
generator needs the last few to count consecutive illegal balls, and the snapshot shows the
last twelve (never fewer than the generator needs). The full history lives in the `balls` table.
"""

from dataclasses import replace
from typing import Any

from krikbuzz.domain.cricket.deliveries import Delivery
from krikbuzz.domain.cricket.models import MatchSetup
from krikbuzz.domain.cricket.serialization import from_data, to_data
from krikbuzz.domain.cricket.state import InningsState as _Innings
from krikbuzz.domain.cricket.state import (
    MatchResult,
    MatchState,
    MatchStatus,
)

KEPT_DELIVERIES = 12  # the generator forces a legal ball after 2 illegal ones; 12 are shown
STATE_FORMAT = 1


def encode_state(state: MatchState) -> dict[str, Any]:
    trimmed = tuple(
        replace(inn, deliveries=inn.deliveries[-KEPT_DELIVERIES:]) for inn in state.innings
    )
    return {
        "format": STATE_FORMAT,
        "innings": to_data(trimmed),
        "status": state.status.value,
        "result": to_data(state.result),
        "delivery_count": state.delivery_count,
    }


def decode_state(data: dict[str, Any], setup: MatchSetup) -> MatchState:
    if data.get("format") != STATE_FORMAT:
        raise ValueError(f"unsupported stored state format: {data.get('format')!r}")
    return MatchState(
        setup=setup,
        innings=tuple(from_data(_Innings, inn) for inn in data["innings"]),
        status=MatchStatus(data["status"]),
        result=from_data(MatchResult, data["result"]),
        delivery_count=data["delivery_count"],
    )


def recent_of(state: MatchState, count: int = 12) -> list[Delivery]:
    """The latest deliveries of the match in order, across an innings change."""
    flat = [d for inn in state.innings for d in inn.deliveries]
    return flat[-count:]
