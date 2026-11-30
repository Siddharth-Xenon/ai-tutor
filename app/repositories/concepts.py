"""SQL for Concepts and Learning Events."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.concept import Concept, LearningEvent


class ConceptRepository:
    """Reads and writes inside the caller's Unit of Work; never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, key: str) -> Concept | None:
        return await self._session.get(Concept, key)

    async def most_recently_touched(self, limit: int) -> Sequence[Concept]:
        result = await self._session.execute(
            select(Concept)
            .order_by(Concept.updated_at.desc(), Concept.display_name)
            .limit(limit)
        )
        return result.scalars().all()

    async def get_or_add(self, key: str, display_name: str) -> Concept:
        """The Concept at ``key``, added as ``unseen`` under ``display_name``
        when there is none (the first spelling seen stays its name)."""
        found = await self.get(key)
        if found is not None:
            return found
        concept = Concept(key=key, display_name=display_name, mastery="unseen")
        concept.streak = 0
        self._session.add(concept)
        await self._session.flush()
        return concept

    async def add_event(
        self,
        concept_key: str,
        *,
        kind: str,
        origin: str,
        correct: bool | None = None,
        tool_use_id: str | None = None,
    ) -> LearningEvent:
        event = LearningEvent(
            concept_key=concept_key,
            kind=kind,
            origin=origin,
            correct=correct,
            tool_use_id=tool_use_id,
        )
        self._session.add(event)
        await self._session.flush()
        return event
