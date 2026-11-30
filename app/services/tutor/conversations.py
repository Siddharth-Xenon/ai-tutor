"""Creating, listing and reopening Conversations."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.database import Database
from app.core.exceptions import ConversationNotFoundError
from app.models.conversation import Conversation, Message
from app.repositories.conversations import ConversationRepository
from app.services.agent.usage import RequestMetadata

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
class ConversationDetail:
    id: str
    title: str
    created_at: datetime
    messages: Sequence[StoredMessage]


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
            return ConversationDetail(row.id, row.title, row.created_at, messages)
