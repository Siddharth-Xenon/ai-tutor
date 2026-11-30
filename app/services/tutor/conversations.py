"""Creating, listing and reopening Conversations."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from app.core.database import Database
from app.core.exceptions import ConversationNotFoundError
from app.models.agent_run import AgentRun
from app.models.conversation import Conversation, Message
from app.repositories.agent_runs import AgentRunRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.quizzes import PendingQuizRepository
from app.services.agent.usage import (
    RequestMetadata,
    UsageTotals,
    from_json,
    totals,
)
from app.services.tutor.quiz import redact, redact_messages
from app.services.tutor.visuals import VISUALIZER, Visual, stored_visual

NEW_TITLE = "New conversation"
TITLE_MAX = 60


def title_from_message(text: str) -> str:
    """Collapse whitespace and cut to ``TITLE_MAX`` characters with an ellipsis."""
    flat = " ".join(text.split())
    if len(flat) <= TITLE_MAX:
        return flat
    return flat[: TITLE_MAX - 1].rstrip() + "…"


@dataclass(frozen=True, slots=True)
class ConversationSummary:
    id: str
    title: str
    created_at: datetime

    @classmethod
    def of(cls, row: Conversation) -> ConversationSummary:
        return cls(row.id, row.title, row.created_at)


@dataclass(frozen=True, slots=True)
class StoredMessage:
    id: int
    role: str
    content: list[dict[str, Any]]
    created_at: datetime
    request: RequestMetadata | None

    @classmethod
    def of(cls, row: Message) -> StoredMessage:
        request = None
        if row.model is not None:
            request = RequestMetadata(
                model=row.model,
                usage=row.usage or {},
                stop_reason=row.stop_reason,
                time_to_first_token_ms=row.time_to_first_token_ms or 0,
                total_ms=row.total_ms or 0,
                cost_usd=row.cost_usd,
            )
        return cls(row.id, row.role, row.content, row.created_at, request)


@dataclass(frozen=True, slots=True)
class AgentRunView:
    id: str
    parent_tool_use_id: str
    agent: str
    model: str
    status: str
    messages: list[dict[str, Any]]
    usage: dict[str, int]
    cost_usd: float | None
    started_at: datetime
    total_ms: int | None
    requests: list[RequestMetadata]
    totals: UsageTotals

    @classmethod
    def of(cls, row: AgentRun) -> AgentRunView:
        requests = [from_json(m["request"]) for m in row.messages if m.get("request")]
        return cls(
            row.id,
            row.parent_tool_use_id,
            row.agent,
            row.model,
            row.status,
            row.messages,
            row.usage,
            row.cost_usd,
            row.started_at,
            row.total_ms,
            requests,
            totals(requests),
        )


@dataclass(frozen=True, slots=True)
class ConversationDetail:
    id: str
    title: str
    created_at: datetime
    messages: Sequence[StoredMessage]
    pending_quiz: PendingQuizView | None
    agent_runs: Sequence[AgentRunView]
    visuals: Sequence[Visual]


@dataclass(frozen=True, slots=True)
class PendingQuizView:
    """A pending Quiz as the browser may see it: no answer key."""

    tool_use_id: str
    quiz: Any


def visuals_of(runs: Sequence[AgentRunView]) -> list[Visual]:
    """The Visuals of completed Visualizer runs, in run order, so a reloaded
    Conversation shows them without the browser parsing run messages."""
    visuals = (
        stored_visual(r.parent_tool_use_id, r.messages)
        for r in runs
        if r.agent == VISUALIZER and r.status == "completed"
    )
    return [v for v in visuals if v is not None]


class ConversationService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def create(self) -> ConversationSummary:
        async with self._database.unit_of_work() as session:
            # uuid7 is time-ordered, so it breaks created_at ties in order.
            row = await ConversationRepository(session).add(
                str(uuid.uuid7()), NEW_TITLE
            )
            return ConversationSummary.of(row)

    async def list_all(self) -> list[ConversationSummary]:
        async with self._database.unit_of_work() as session:
            rows = await ConversationRepository(session).list_newest_first()
            return [ConversationSummary.of(r) for r in rows]

    async def get(self, conversation_id: str) -> ConversationDetail:
        async with self._database.unit_of_work() as session:
            repository = ConversationRepository(session)
            row = await repository.get(conversation_id)
            if row is None:
                raise ConversationNotFoundError(conversation_id)
            messages = [
                StoredMessage.of(m) for m in await repository.messages(conversation_id)
            ]
            runs = [
                AgentRunView.of(r)
                for r in await AgentRunRepository(session).for_conversation(
                    conversation_id
                )
            ]
            visuals = visuals_of(runs)
            pending = await PendingQuizRepository(session).get(conversation_id)
            if pending is None:
                return ConversationDetail(
                    row.id, row.title, row.created_at, messages, None, runs, visuals
                )
            # While the Quiz waits, its answer key stays on the server.
            contents = redact_messages(
                [m.content for m in messages], pending.tool_use_id
            )
            messages = [
                replace(m, content=c) for m, c in zip(messages, contents, strict=True)
            ]
            # A Grader run under the pending Quiz opens with a brief that holds
            # the reference answer, so its messages are withheld too.
            runs = [
                replace(r, messages=[])
                if r.parent_tool_use_id == pending.tool_use_id
                else r
                for r in runs
            ]
            view = PendingQuizView(pending.tool_use_id, redact(pending.quiz))
            return ConversationDetail(
                row.id, row.title, row.created_at, messages, view, runs, visuals
            )
