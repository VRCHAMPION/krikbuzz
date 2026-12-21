"""Outcome construction and the rules every delivery must satisfy (no match state needed)."""

import pytest

from krikbuzz.domain.cricket.deliveries import (
    BatterEnd,
    DeliveryOutcome,
    DismissalKind,
    Extra,
    Wicket,
    dismissal_allowed,
    outcome_problems,
    resolve_extra,
    validate_outcome,
)
from krikbuzz.domain.cricket.errors import InvalidDelivery

K = DismissalKind
W = Extra.WIDE
NB = Extra.NO_BALL


def test_constructors_separate_the_kinds_of_runs() -> None:
    single = DeliveryOutcome.hit(1)
    assert (single.bat_runs, single.physical_runs, single.boundary) == (1, 1, None)
    four = DeliveryOutcome.hit(4)
    assert (four.bat_runs, four.physical_runs, four.boundary) == (4, 0, 4)
    wide = DeliveryOutcome.wide(2)  # 1 penalty + 2 run
    assert (wide.extra_runs, wide.physical_runs, wide.total_runs, wide.bowler_runs) == (3, 2, 3, 3)
    no_ball = DeliveryOutcome.no_ball(1)
    assert (no_ball.total_runs, no_ball.bat_runs, no_ball.bowler_runs) == (2, 1, 2)
    assert not no_ball.is_legal and no_ball.faced_by_striker
    bye = DeliveryOutcome.bye(2)
    assert (bye.total_runs, bye.bowler_runs, bye.bat_runs) == (2, 0, 0)
    assert DeliveryOutcome.bye(4).boundary == 4 and not DeliveryOutcome.bye(4).is_bat_boundary
    assert DeliveryOutcome.wide_boundary().total_runs == 5
    assert not DeliveryOutcome.wide().faced_by_striker


def test_constructor_rejects_impossible_bat_runs() -> None:
    with pytest.raises(InvalidDelivery):
        DeliveryOutcome.hit(5)


def test_no_ball_takes_precedence_over_wide() -> None:
    assert resolve_extra(wide=True, no_ball=True) is Extra.NO_BALL
    assert resolve_extra(wide=True, no_ball=False) is Extra.WIDE
    assert resolve_extra(wide=False, no_ball=False) is Extra.NONE


@pytest.mark.parametrize(
    "outcome",
    [
        DeliveryOutcome.dot(),
        *(DeliveryOutcome.hit(n) for n in (1, 2, 3, 4, 6)),
        *(DeliveryOutcome.wide(n) for n in (0, 1, 2, 3)),
        DeliveryOutcome.wide_boundary(),
        *(DeliveryOutcome.no_ball(n) for n in (0, 1, 2, 3, 4, 6)),
        *(DeliveryOutcome.bye(n) for n in (1, 2, 3, 4)),
        *(DeliveryOutcome.leg_bye(n) for n in (1, 2, 3, 4)),
    ],
)
def test_every_supported_combination_is_valid(outcome: DeliveryOutcome) -> None:
    assert outcome_problems(outcome) == []


@pytest.mark.parametrize(
    "outcome",
    [
        DeliveryOutcome(
            W, bat_runs=1, extra_runs=1, physical_runs=0
        ),  # wide cannot score off the bat
        DeliveryOutcome(W, extra_runs=0),  # a wide is worth at least 1
        DeliveryOutcome(W, extra_runs=5, boundary=6),  # no wide six
        DeliveryOutcome(W, extra_runs=2, physical_runs=0),  # runs completed must match
        DeliveryOutcome(NB, extra_runs=0),  # no-ball penalty missing
        DeliveryOutcome(NB, extra_runs=2),  # penalty is exactly one
        DeliveryOutcome(extra_runs=1),  # extras need an extra type
        DeliveryOutcome(bat_runs=5),
        DeliveryOutcome(bat_runs=4),  # boundary classification missing
        DeliveryOutcome(bat_runs=1, physical_runs=0),  # a run must be physically run
        DeliveryOutcome(bat_runs=4, physical_runs=4, boundary=4),  # boundaries are not run
        DeliveryOutcome(Extra.BYE, extra_runs=0),
        DeliveryOutcome(Extra.BYE, bat_runs=1, extra_runs=1, physical_runs=1),
        DeliveryOutcome(Extra.LEG_BYE, extra_runs=4, physical_runs=4),  # 4 is a boundary
        DeliveryOutcome(boundary=5),
    ],
)
def test_invalid_combinations_are_rejected(outcome: DeliveryOutcome) -> None:
    assert outcome_problems(outcome)
    with pytest.raises(InvalidDelivery):
        validate_outcome(outcome)


# (kind, legal ball, wide, no-ball, free hit): where each dismissal is possible.
DISMISSAL_MATRIX = [
    (K.BOWLED, True, False, False, False),
    (K.CAUGHT, True, False, False, False),
    (K.LBW, True, False, False, False),
    (K.STUMPED, True, True, False, False),
    (K.RUN_OUT, True, True, True, True),
]


@pytest.mark.parametrize(("kind", "legal", "wide", "no_ball", "free_hit"), DISMISSAL_MATRIX)
def test_dismissal_matrix(
    kind: DismissalKind, legal: bool, wide: bool, no_ball: bool, free_hit: bool
) -> None:
    assert dismissal_allowed(kind, Extra.NONE, free_hit=False) is legal
    assert dismissal_allowed(kind, W, free_hit=False) is wide
    assert dismissal_allowed(kind, NB, free_hit=False) is no_ball
    assert dismissal_allowed(kind, Extra.NONE, free_hit=True) is free_hit


def with_wicket(
    base: DeliveryOutcome, kind: DismissalKind, end: BatterEnd = BatterEnd.STRIKER
) -> DeliveryOutcome:
    return base.with_wicket(Wicket(kind, end, "x"))


@pytest.mark.parametrize(
    ("outcome", "free_hit"),
    [
        (with_wicket(DeliveryOutcome.no_ball(), K.BOWLED), False),
        (with_wicket(DeliveryOutcome.no_ball(), K.CAUGHT), False),
        (with_wicket(DeliveryOutcome.wide(), K.BOWLED), False),
        (with_wicket(DeliveryOutcome.dot(), K.BOWLED), True),  # free hit
        (with_wicket(DeliveryOutcome.dot(), K.CAUGHT), True),
        (with_wicket(DeliveryOutcome.dot(), K.LBW), True),
        (with_wicket(DeliveryOutcome.dot(), K.STUMPED), True),
        (
            with_wicket(DeliveryOutcome.bye(), K.BOWLED),
            False,
        ),  # bye means the ball missed everything
        (with_wicket(DeliveryOutcome.hit(1), K.BOWLED), False),  # no runs when bowled
        (
            with_wicket(DeliveryOutcome.dot(), K.BOWLED, BatterEnd.NON_STRIKER),
            False,
        ),  # only the striker
        (with_wicket(DeliveryOutcome.hit(2), K.RUN_OUT), False),  # unsupported: 2 completed
        (with_wicket(DeliveryOutcome.hit(4), K.RUN_OUT), False),  # cannot run out on a boundary
    ],
)
def test_illegal_dismissal_combinations_are_rejected(
    outcome: DeliveryOutcome, free_hit: bool
) -> None:
    with pytest.raises(InvalidDelivery):
        validate_outcome(outcome, free_hit=free_hit)


@pytest.mark.parametrize(
    ("outcome", "free_hit"),
    [
        (with_wicket(DeliveryOutcome.dot(), K.RUN_OUT), True),
        (with_wicket(DeliveryOutcome.no_ball(), K.RUN_OUT), False),
        (with_wicket(DeliveryOutcome.wide(), K.STUMPED), False),
        (with_wicket(DeliveryOutcome.hit(1), K.RUN_OUT, BatterEnd.NON_STRIKER), False),
        (with_wicket(DeliveryOutcome.bye(1), K.RUN_OUT), False),
    ],
)
def test_permitted_dismissal_combinations_validate(
    outcome: DeliveryOutcome, free_hit: bool
) -> None:
    validate_outcome(outcome, free_hit=free_hit)


def test_run_out_is_never_credited_to_the_bowler() -> None:
    assert not Wicket(K.RUN_OUT).credited_to_bowler
    assert all(Wicket(k).credited_to_bowler for k in (K.BOWLED, K.CAUGHT, K.LBW, K.STUMPED))
