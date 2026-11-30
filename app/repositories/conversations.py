"""SQL for Conversations and their Messages."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Conversation, Message, ReplyNotice


class ConversationRepository:
    """Reads and writes inside the caller's Unit of Work; never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, conversation_id: str, title: str) -> Conversation:
        conversation = Conversation(id=conversation_id, title=title)
        self._session.add(conversation)
        await self._session.flush()
        return conversation

    async def get(self, conversation_id: str) -> Conversation | None:
        return await self._session.get(Conversation, conversation_id)

    async def list_newest_first(self) -> Sequence[Conversation]:
        result = await self._session.execute(
            select(Conversation).order_by(
                Conversation.created_at.desc(), Conversation.id.desc()
            )
        )
        return result.scalars().all()

    async def messages(self, conversation_id: str) -> Sequence[Message]:
        result = await self._session.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.id)
        )
        return result.scalars().all()

    async def last_message_with_role(
        self, conversation_id: str, role: str
    ) -> Message | None:
        result = await self._session.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.role == role)
            .order_by(Message.id.desc())
            .limit(1)
        )
        return result.scalars().first()

    async def add_notice(self, conversation_id: str, kind: str) -> None:
        """Record why the reply ended, after the last stored message (none
        is recorded before the first message)."""
        result = await self._session.execute(
            select(Message.id)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.id.desc())
            .limit(1)
        )
        after = result.scalar_one_or_none()
        if after is None:
            return
        self._session.add(
            ReplyNotice(
                conversation_id=conversation_id, after_message_id=after, kind=kind
            )
        )
        await self._session.flush()

    async def notices(self, conversation_id: str) -> Sequence[ReplyNotice]:
        result = await self._session.execute(
            select(ReplyNotice)
            .where(ReplyNotice.conversation_id == conversation_id)
            .order_by(ReplyNotice.id)
        )
        return result.scalars().all()

    async def has_messages(self, conversation_id: str) -> bool:
        result = await self._session.execute(
            select(Message.id).where(Message.conversation_id == conversation_id)
        )
        return result.first() is not None

    async def add_message(
        self,
        conversation_id: str,
        role: str,
        content: list[dict[str, Any]],
        *,
        model: str | None = None,
        usage: dict[str, int] | None = None,
        stop_reason: str | None = None,
        time_to_first_token_ms: int | None = None,
        total_ms: int | None = None,
        cost_usd: float | None = None,
    ) -> Message:
        message = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
            model=model,
            usage=usage,
            stop_reason=stop_reason,
            time_to_first_token_ms=time_to_first_token_ms,
            total_ms=total_ms,
            cost_usd=cost_usd,
        )
        self._session.add(message)
        await self._session.flush()
        return message
