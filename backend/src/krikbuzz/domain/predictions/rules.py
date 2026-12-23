"""Prediction bucket classification, eligibility windows and scoring rules (pure stdlib)."""

from typing import Literal

Bucket = Literal["0-5", "6-10", "11+"]

BUCKETS: tuple[Bucket, ...] = ("0-5", "6-10", "11+")
VOID_REASONS: tuple[str, ...] = ("innings_ended", "cycle_abandoned")
MAX_OVER = 20
CLOSED_OVER = 21  # sentinel: no eligible over remains in the current innings


def bucket_index(bucket: str) -> int:
    if bucket == "0-5":
        return 0
    if bucket == "6-10":
        return 1
    if bucket == "11+":
        return 2
    raise ValueError(f"invalid prediction bucket: {bucket!r}")


def bucket_for_runs(runs: int) -> Bucket:
    if runs < 0:
        raise ValueError(f"over runs cannot be negative: {runs}")
    if runs <= 5:
        return "0-5"
    if runs <= 10:
        return "6-10"
    return "11+"


def score_prediction(predicted: str, actual: str) -> int:
    """Exact bucket = 10, adjacent = 3, opposite = 0."""
    diff = abs(bucket_index(predicted) - bucket_index(actual))
    if diff == 0:
        return 10
    if diff == 1:
        return 3
    return 0


def gate_from_innings(
    *, innings_no: int, over_no: int, over_attempts: int, ended: object
) -> tuple[int, int]:
    """Compute authoritative `(innings, next_over_no)` gate from the current innings state.

    - Before any delivery attempt in `over_no`, `over_attempts == 0` so `over_no` stays open.
    - After the first physical delivery attempt (legal, wide, or no-ball), `over_attempts > 0`
      so `over_no` is locked and `over_no + 1` (capped at `CLOSED_OVER`) is next.
    - When an innings ends, no more overs of that innings are open (`CLOSED_OVER`).
    """
    if innings_no not in (1, 2):
        raise ValueError(f"invalid innings number: {innings_no}")
    if ended is not None:
        return innings_no, CLOSED_OVER
    if over_attempts > 0:
        return innings_no, min(over_no + 1, CLOSED_OVER)
    return innings_no, min(max(over_no, 1), CLOSED_OVER)


def is_over_open(
    *, gate_innings: int, gate_next_over: int, target_innings: int, target_over: int
) -> bool:
    """Return True iff `(target_innings, target_over)` is open under the locked stream gate.

    Per PRED-002.1 (AMB-10): any unstarted over of the current cycle is open, including
    second-innings overs (1..20) while the first innings is in progress.
    """
    if target_innings not in (1, 2) or not 1 <= target_over <= MAX_OVER:
        return False
    if target_innings == gate_innings:
        return target_over >= gate_next_over
    return gate_innings == 1 and target_innings == 2


def prediction_window(gate_innings: int, gate_next_over: int) -> dict[str, int | None]:
    """Public snapshot representation of the next eligible over (or None when closed)."""
    if gate_innings == 1 and gate_next_over > MAX_OVER:
        return {"innings": 2, "nextOpenOver": 1}
    if gate_next_over > MAX_OVER:
        return {"innings": gate_innings, "nextOpenOver": None}
    return {"innings": gate_innings, "nextOpenOver": gate_next_over}
