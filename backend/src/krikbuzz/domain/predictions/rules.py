"""Prediction bucket classification, eligibility windows and scoring rules (pure stdlib)."""

from collections.abc import Sequence
from typing import Literal

Bucket = Literal["0-5", "6-10", "11+"]

BUCKETS: tuple[Bucket, ...] = ("0-5", "6-10", "11+")
VOID_REASONS: tuple[str, ...] = ("innings_ended", "cycle_abandoned")
MAX_OVER = 20
CLOSED_OVER = 21  # sentinel: no eligible over remains in the current innings
POINTS_EXACT = 10
POINTS_ADJACENT = 3
POINTS_OPPOSITE = 0


def bucket_index(bucket: str) -> int:
    if bucket == "0-5":
        return 0
    if bucket == "6-10":
        return 1
    if bucket == "11+":
        return 2
    raise ValueError(f"invalid prediction bucket: {bucket!r}")


def classify_bucket(total_runs: int) -> Bucket:
    """Classify an authoritative over total (including extras) into a prediction bucket."""
    if isinstance(total_runs, bool) or not isinstance(total_runs, int):
        raise ValueError(f"over runs must be an integer, got {total_runs!r}")
    if total_runs < 0:
        raise ValueError(f"over runs cannot be negative: {total_runs}")
    if total_runs <= 5:
        return "0-5"
    if total_runs <= 10:
        return "6-10"
    return "11+"


def bucket_for_runs(runs: int) -> Bucket:
    return classify_bucket(runs)


def is_exact_prediction(predicted_bucket: str, actual_bucket: str) -> bool:
    return bucket_index(predicted_bucket) == bucket_index(actual_bucket)


def is_adjacent_prediction(predicted_bucket: str, actual_bucket: str) -> bool:
    return abs(bucket_index(predicted_bucket) - bucket_index(actual_bucket)) == 1


def calculate_points(predicted_bucket: str, actual_bucket: str) -> int:
    """Official scoring matrix: exact = 10, adjacent = 3, opposite = 0."""
    diff = abs(bucket_index(predicted_bucket) - bucket_index(actual_bucket))
    if diff == 0:
        return POINTS_EXACT
    if diff == 1:
        return POINTS_ADJACENT
    return POINTS_OPPOSITE


def score_prediction(predicted: str, actual: str) -> int:
    return calculate_points(predicted, actual)


def derive_outcome_counts(*, points: int, settled: int, exact: int) -> tuple[int, int]:
    """Derive `(adjacent, incorrect)` exactly from cumulative `(points, settled, exact)`.

    Because 10*exact + 3*adjacent == points, this bijection requires no extra scan.
    """
    remainder = points - (POINTS_EXACT * exact)
    if remainder < 0 or remainder % POINTS_ADJACENT != 0:
        raise ValueError(
            f"inconsistent aggregate totals: points={points}, settled={settled}, exact={exact}"
        )
    adjacent = remainder // POINTS_ADJACENT
    incorrect = settled - exact - adjacent
    if incorrect < 0:
        raise ValueError(
            f"inconsistent aggregate totals: points={points}, settled={settled}, exact={exact}"
        )
    return adjacent, incorrect


def compute_accuracy(exact: int, settled: int) -> float:
    """Exact-bucket accuracy percentage rounded to 2 decimal places (0.0 when settled == 0)."""
    if settled <= 0:
        return 0.0
    return round((exact * 100.0) / settled, 2)


def compute_streaks(chronological_outcomes: Sequence[tuple[str, int | None]]) -> tuple[int, int]:
    """Compute `(current_streak, longest_streak)` of consecutive exact predictions.

    Inputs must be ordered by cricket chronology `(cycle_no, innings, over_no)`.
    Void and pending entries do not break a streak; adjacent (3) and opposite (0) reset it.
    """
    current = 0
    longest = 0
    for status, points in chronological_outcomes:
        if status != "settled":
            continue
        if points == POINTS_EXACT:
            current += 1
            if current > longest:
                longest = current
        else:
            current = 0
    return current, longest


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
