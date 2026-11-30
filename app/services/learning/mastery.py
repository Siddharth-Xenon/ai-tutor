"""The Mastery state machine (pure) and recording answer Learning Events.

``unseen -> introduced -> practicing -> mastered``. Mastery changes only
through Learning Events; the full table is in the spec's "Domain rules".
Known limit: two correct answers in a row reach ``mastered``, even inside one
Quiz and even by guessing.
"""

from dataclasses import dataclass
from typing import Literal

from app.repositories.concepts import ConceptRepository
from app.services.learning.concepts import concept_key, display_name

type MasteryEvent = Literal["explained", "correct", "wrong"]

MASTERED_STREAK = 2


@dataclass(frozen=True, slots=True)
class MasteryState:
    mastery: str
    streak: int


def apply_event(state: MasteryState, event: MasteryEvent | str) -> MasteryState:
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


async def record_answer(
    repository: ConceptRepository,
    name: str,
    *,
    correct: bool,
    origin: str,
    tool_use_id: str,
) -> str:
    """Write one ``answer`` Learning Event inside the caller's Unit of Work,
    apply the state machine, and return the Concept's new Mastery."""
    key = concept_key(name)
    if not key:
        raise ValueError("A Concept name must not be blank")
    concept = await repository.get(key) or await repository.add(key, display_name(name))
    await repository.add_event(
        key, kind="answer", origin=origin, correct=correct, tool_use_id=tool_use_id
    )
    after = apply_event(
        MasteryState(concept.mastery, concept.streak),
        "correct" if correct else "wrong",
    )
    concept.mastery, concept.streak = after.mastery, after.streak
    return after.mastery
