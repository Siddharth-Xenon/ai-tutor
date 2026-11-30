"""Seam 3: the full Mastery state machine as an input table (spec "Domain rules")."""

import pytest

from app.models.concept import Mastery
from app.services.learning.mastery import MasteryEvent, MasteryState, apply_event


@pytest.mark.parametrize(
    ("mastery", "streak", "event", "expected"),
    [
        ("unseen", 0, "explained", ("introduced", 0)),
        ("unseen", 0, "correct", ("practicing", 1)),
        ("introduced", 0, "correct", ("practicing", 1)),
        ("unseen", 0, "wrong", ("practicing", 0)),
        ("introduced", 0, "wrong", ("practicing", 0)),
        ("practicing", 1, "correct", ("mastered", 2)),
        ("practicing", 0, "correct", ("practicing", 1)),
        ("practicing", 1, "wrong", ("practicing", 0)),
        ("practicing", 0, "wrong", ("practicing", 0)),
        ("mastered", 2, "correct", ("mastered", 2)),
        ("mastered", 2, "wrong", ("practicing", 0)),
        ("introduced", 0, "explained", ("introduced", 0)),
        ("practicing", 1, "explained", ("practicing", 1)),
        ("mastered", 2, "explained", ("mastered", 2)),
    ],
)
def test_mastery_moves_only_as_the_table_says(
    mastery: Mastery, streak: int, event: MasteryEvent, expected: tuple[Mastery, int]
) -> None:
    assert apply_event(MasteryState(mastery, streak), event) == MasteryState(*expected)
