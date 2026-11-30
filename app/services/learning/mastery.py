"""The Mastery state machine (pure: no I/O).

``unseen -> introduced -> practicing -> mastered``. Mastery changes only
through Learning Events; the full table is in the spec's "Domain rules".
Known limit: two correct answers in a row reach ``mastered``, even inside one
Quiz and even by guessing.
"""

from dataclasses import dataclass
from typing import Literal

from app.models.concept import Mastery

type MasteryEvent = Literal["explained", "correct", "wrong"]

MASTERED_STREAK = 2


@dataclass(frozen=True, slots=True)
class MasteryState:
    mastery: Mastery
    streak: int


def apply_event(state: MasteryState, event: MasteryEvent) -> MasteryState:
    """The next Mastery and streak after one Learning Event."""
    if event == "explained":
        if state.mastery == "unseen":
            return MasteryState("introduced", 0)
        return state
    correct = event == "correct"
    if state.mastery == "mastered":
        return state if correct else MasteryState("practicing", 0)
    if state.mastery == "practicing":
        if not correct:
            return MasteryState("practicing", 0)
        streak = state.streak + 1
        if streak >= MASTERED_STREAK:
            return MasteryState("mastered", MASTERED_STREAK)
        return MasteryState("practicing", streak)
    # unseen / introduced
    return MasteryState("practicing", 1 if correct else 0)
