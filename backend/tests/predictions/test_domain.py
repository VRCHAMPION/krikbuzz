"""Pure unit tests for prediction buckets, scoring, streaks, eligibility and snapshot window."""

import pytest

from krikbuzz.domain.predictions import (
    CLOSED_OVER,
    bucket_for_runs,
    calculate_points,
    classify_bucket,
    compute_accuracy,
    compute_streaks,
    derive_outcome_counts,
    gate_from_innings,
    is_adjacent_prediction,
    is_exact_prediction,
    is_over_open,
    prediction_window,
    score_prediction,
)


@pytest.mark.parametrize(
    ("runs", "expected"),
    [(0, "0-5"), (5, "0-5"), (6, "6-10"), (10, "6-10"), (11, "11+"), (36, "11+"), (100, "11+")],
)
def test_classify_bucket(runs: int, expected: str) -> None:
    assert classify_bucket(runs) == expected
    assert bucket_for_runs(runs) == expected


@pytest.mark.parametrize("bad", [-1, -100, True, False, 5.0, "5"])
def test_classify_bucket_rejects_invalid_inputs(bad: object) -> None:
    with pytest.raises(ValueError):
        classify_bucket(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("predicted", "actual", "points", "exact", "adjacent"),
    [
        ("0-5", "0-5", 10, True, False),
        ("0-5", "6-10", 3, False, True),
        ("0-5", "11+", 0, False, False),
        ("6-10", "0-5", 3, False, True),
        ("6-10", "6-10", 10, True, False),
        ("6-10", "11+", 3, False, True),
        ("11+", "0-5", 0, False, False),
        ("11+", "6-10", 3, False, True),
        ("11+", "11+", 10, True, False),
    ],
)
def test_full_scoring_matrix(
    predicted: str, actual: str, points: int, exact: bool, adjacent: bool
) -> None:
    assert calculate_points(predicted, actual) == points
    assert score_prediction(predicted, actual) == points
    assert is_exact_prediction(predicted, actual) is exact
    assert is_adjacent_prediction(predicted, actual) is adjacent


@pytest.mark.parametrize("bad", ["", "0-4", "6\u201310", "11+ ", "invalid"])
def test_scoring_rejects_invalid_buckets(bad: str) -> None:
    with pytest.raises(ValueError):
        calculate_points(bad, "0-5")
    with pytest.raises(ValueError):
        calculate_points("0-5", bad)


def test_derive_outcome_counts_and_accuracy() -> None:
    assert derive_outcome_counts(points=0, settled=0, exact=0) == (0, 0)
    assert derive_outcome_counts(points=16, settled=4, exact=1) == (2, 1)
    assert derive_outcome_counts(points=30, settled=3, exact=3) == (0, 0)
    assert derive_outcome_counts(points=0, settled=3, exact=0) == (0, 3)
    with pytest.raises(ValueError):
        derive_outcome_counts(points=5, settled=1, exact=0)
    with pytest.raises(ValueError):
        derive_outcome_counts(points=16, settled=2, exact=1)
    assert compute_accuracy(0, 0) == 0.0
    assert compute_accuracy(2, 3) == 66.67
    assert compute_accuracy(3, 3) == 100.0


def test_compute_streaks_handles_voids_pending_and_adjacent() -> None:
    assert compute_streaks([]) == (0, 0)
    assert compute_streaks([("pending", None), ("void", None)]) == (0, 0)
    # Exact, exact, void (does not break), exact -> streak 3; adjacent resets -> exact
    outcomes = [
        ("settled", 10),
        ("settled", 10),
        ("void", None),
        ("settled", 10),
        ("pending", None),
        ("settled", 3),
        ("settled", 10),
        ("settled", 0),
        ("settled", 10),
        ("void", None),
        ("settled", 10),
    ]
    assert compute_streaks(outcomes) == (2, 3)


def test_gate_from_innings_covers_all_boundaries() -> None:
    assert gate_from_innings(innings_no=1, over_no=1, over_attempts=0, ended=None) == (1, 1)
    assert gate_from_innings(innings_no=1, over_no=8, over_attempts=0, ended=None) == (1, 8)
    assert gate_from_innings(innings_no=1, over_no=8, over_attempts=1, ended=None) == (1, 9)
    assert gate_from_innings(innings_no=1, over_no=9, over_attempts=0, ended=None) == (1, 9)
    assert gate_from_innings(innings_no=1, over_no=20, over_attempts=1, ended=None) == (1, 21)
    assert gate_from_innings(innings_no=2, over_no=20, over_attempts=1, ended=None) == (2, 21)
    assert gate_from_innings(innings_no=2, over_no=14, over_attempts=2, ended="all_out") == (
        2,
        CLOSED_OVER,
    )


def test_is_over_open_rules() -> None:
    assert not is_over_open(gate_innings=1, gate_next_over=9, target_innings=1, target_over=8)
    assert is_over_open(gate_innings=1, gate_next_over=9, target_innings=1, target_over=9)
    assert is_over_open(gate_innings=1, gate_next_over=9, target_innings=1, target_over=20)
    assert is_over_open(gate_innings=1, gate_next_over=9, target_innings=2, target_over=1)
    assert is_over_open(gate_innings=1, gate_next_over=21, target_innings=2, target_over=1)
    assert not is_over_open(gate_innings=1, gate_next_over=21, target_innings=1, target_over=20)
    assert not is_over_open(gate_innings=2, gate_next_over=5, target_innings=1, target_over=20)
    assert not is_over_open(gate_innings=2, gate_next_over=5, target_innings=2, target_over=4)
    assert is_over_open(gate_innings=2, gate_next_over=5, target_innings=2, target_over=5)
    assert not is_over_open(gate_innings=2, gate_next_over=21, target_innings=2, target_over=20)


def test_prediction_window_snapshot_shape() -> None:
    assert prediction_window(1, 9) == {"innings": 1, "nextOpenOver": 9}
    assert prediction_window(1, 21) == {"innings": 2, "nextOpenOver": 1}
    assert prediction_window(2, 12) == {"innings": 2, "nextOpenOver": 12}
    assert prediction_window(2, 21) == {"innings": 2, "nextOpenOver": None}
