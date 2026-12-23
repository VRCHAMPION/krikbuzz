"""Pure unit tests for prediction buckets, scoring, eligibility and snapshot window."""

import pytest

from krikbuzz.domain.predictions import (
    CLOSED_OVER,
    bucket_for_runs,
    gate_from_innings,
    is_over_open,
    prediction_window,
    score_prediction,
)


@pytest.mark.parametrize(
    ("runs", "expected"),
    [(0, "0-5"), (5, "0-5"), (6, "6-10"), (10, "6-10"), (11, "11+"), (36, "11+")],
)
def test_bucket_for_runs(runs: int, expected: str) -> None:
    assert bucket_for_runs(runs) == expected


@pytest.mark.parametrize(
    ("predicted", "actual", "points"),
    [
        ("0-5", "0-5", 10),
        ("6-10", "6-10", 10),
        ("11+", "11+", 10),
        ("0-5", "6-10", 3),
        ("6-10", "0-5", 3),
        ("6-10", "11+", 3),
        ("11+", "6-10", 3),
        ("0-5", "11+", 0),
        ("11+", "0-5", 0),
    ],
)
def test_score_matrix(predicted: str, actual: str, points: int) -> None:
    assert score_prediction(predicted, actual) == points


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
    # Innings 1, over 8 started -> over 8 closed, over 9..20 open, all of innings 2 open.
    assert not is_over_open(gate_innings=1, gate_next_over=9, target_innings=1, target_over=8)
    assert is_over_open(gate_innings=1, gate_next_over=9, target_innings=1, target_over=9)
    assert is_over_open(gate_innings=1, gate_next_over=9, target_innings=1, target_over=20)
    assert is_over_open(gate_innings=1, gate_next_over=9, target_innings=2, target_over=1)
    assert is_over_open(gate_innings=1, gate_next_over=21, target_innings=2, target_over=1)
    assert not is_over_open(gate_innings=1, gate_next_over=21, target_innings=1, target_over=20)

    # Innings 2, over 5 open -> innings 1 closed, innings 2 overs 1..4 closed, 5..20 open.
    assert not is_over_open(gate_innings=2, gate_next_over=5, target_innings=1, target_over=20)
    assert not is_over_open(gate_innings=2, gate_next_over=5, target_innings=2, target_over=4)
    assert is_over_open(gate_innings=2, gate_next_over=5, target_innings=2, target_over=5)
    assert not is_over_open(gate_innings=2, gate_next_over=21, target_innings=2, target_over=20)


def test_prediction_window_snapshot_shape() -> None:
    assert prediction_window(1, 9) == {"innings": 1, "nextOpenOver": 9}
    assert prediction_window(1, 21) == {"innings": 2, "nextOpenOver": 1}
    assert prediction_window(2, 12) == {"innings": 2, "nextOpenOver": 12}
    assert prediction_window(2, 21) == {"innings": 2, "nextOpenOver": None}
