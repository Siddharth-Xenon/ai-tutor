"""SQL for pending Quizzes."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.quiz import PendingQuiz


class PendingQuizRepository:
    """Reads and writes inside the caller's Unit of Work; never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, conversation_id: str) -> PendingQuiz | None:
        return await self._session.get(PendingQuiz, conversation_id)

    async def add(
        self,
        conversation_id: str,
        tool_use_id: str,
        quiz: dict[str, Any],
        held_results: list[dict[str, Any]],
    ) -> PendingQuiz:
        row = PendingQuiz(
            conversation_id=conversation_id,
            tool_use_id=tool_use_id,
            quiz=quiz,
            held_results=held_results,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def delete(self, row: PendingQuiz) -> None:
        await self._session.delete(row)
        await self._session.flush()
