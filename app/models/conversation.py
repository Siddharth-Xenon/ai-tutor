"""Conversation and Message: content blocks as JSON, request metadata beside them."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.utils.clock import utc_now


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )


class Message(Base):
    """One stored message. ``content`` is the exact API blocks (ADR-0002).

    The request columns are null for messages no model request produced
    (the User's own messages).
    """

    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )

    model: Mapped[str | None] = mapped_column(String(64), default=None)
    usage: Mapped[dict[str, int] | None] = mapped_column(JSON, default=None)
    stop_reason: Mapped[str | None] = mapped_column(Text, default=None)
    time_to_first_token_ms: Mapped[int | None] = mapped_column(Integer, default=None)
    total_ms: Mapped[int | None] = mapped_column(Integer, default=None)
    cost_usd: Mapped[float | None] = mapped_column(Float, default=None)


class ReplyNotice(Base):
    """Why a reply ended, where no stored message says so: ``stopped`` (Stop
    or a disconnect) or ``tool_round_cap``. ``max_tokens`` and ``refusal``
    are the stored response's stop reason, so they need no row.

    ``after_message_id`` is the last message stored when the reply ended. Not
    part of history: the model never sees it.
    """

    __tablename__ = "reply_notices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    after_message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )
