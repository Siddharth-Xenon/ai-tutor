"""SQL for agent runs."""

from collections.abc import Sequence
from datetime import UTC
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun
from app.utils.clock import utc_now


class AgentRunRepository:
    """Reads and writes inside the caller's Unit of Work; never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        run_id: str,
        conversation_id: str,
        parent_tool_use_id: str,
        agent: str,
        model: str,
    ) -> AgentRun:
        row = AgentRun(
            id=run_id,
            conversation_id=conversation_id,
            parent_tool_use_id=parent_tool_use_id,
            agent=agent,
            model=model,
            status="running",
            messages=[],
            usage={},
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def append_message(
        self,
        run_id: str,
        message: dict[str, Any],
        usage: dict[str, int] | None,
        cost_usd: float | None,
    ) -> None:
        row = await self._get(run_id)
        # JSON columns are replaced, not mutated, so the change is tracked.
        row.messages = [*row.messages, message]
        if usage is not None:
            row.usage = _add(row.usage, usage)
        if cost_usd is not None:
            row.cost_usd = (row.cost_usd or 0.0) + cost_usd
        await self._session.flush()

    async def finish(self, run_id: str, status: str) -> None:
        row = await self._get(run_id)
        now = utc_now()
        started = row.started_at
        if started.tzinfo is None:  # SQLite returns naive datetimes
            started = started.replace(tzinfo=UTC)
        row.status = status
        row.finished_at = now
        row.total_ms = round((now - started).total_seconds() * 1000)
        await self._session.flush()

    async def for_conversation(self, conversation_id: str) -> Sequence[AgentRun]:
        result = await self._session.execute(
            select(AgentRun)
            .where(AgentRun.conversation_id == conversation_id)
            .order_by(AgentRun.started_at, AgentRun.id)
        )
        return result.scalars().all()

    async def _get(self, run_id: str) -> AgentRun:
        row = await self._session.get(AgentRun, run_id)
        if row is None:
            raise LookupError(f"No agent run {run_id}")
        return row


def _add(total: dict[str, int], more: dict[str, int]) -> dict[str, int]:
    keys = total.keys() | more.keys()
    return {k: total.get(k, 0) + more.get(k, 0) for k in sorted(keys)}
