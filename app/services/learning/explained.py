"""Recording that the Tutor explained a Concept.

``explained`` can only move a Concept from ``unseen`` to ``introduced``; at
any other Mastery it is recorded and changes nothing (ADR-0006).
"""

import asyncio
from dataclasses import dataclass

from app.core.database import Database
from app.repositories.concepts import ConceptRepository
from app.services.learning.concepts import concept_key, display_name
from app.services.learning.mastery import MasteryState, apply_event


@dataclass(frozen=True, slots=True)
class ConceptMastery:
    concept: str
    mastery: str


def mastery_after_explained(mastery: str) -> str:
    return apply_event(MasteryState(mastery, 0), "explained").mastery


class ExplainedRecorder:
    def __init__(self, database: Database) -> None:
        self._database = database
        # Concurrent calls in one response may name the same new Concept;
        # serializing them keeps "first spelling wins" and avoids a key clash.
        self._lock = asyncio.Lock()

    async def mark_explained(self, name: str) -> ConceptMastery:
        """Write an ``explained`` Learning Event with origin ``tutor``."""
        key = concept_key(name)
        if not key:
            raise ValueError("A Concept name must not be blank")
        async with self._lock, self._database.unit_of_work() as session:
            repository = ConceptRepository(session)
            concept = await repository.get(key) or await repository.add(
                key, display_name(name)
            )
            await repository.add_event(key, kind="explained", origin="tutor")
            concept.mastery = mastery_after_explained(concept.mastery)
            return ConceptMastery(concept.display_name, concept.mastery)
