"""PendingQuiz: a Tutor run paused on ``ask_quiz``, waiting for the User."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _now() -> datetime:
    return datetime.now(UTC)


class PendingQuiz(Base):
    """At most one per Conversation. ``quiz`` is the full ``ask_quiz`` input,
    answer key included; ``held_results`` are the other calls' results from
    the same response, sent with the Quiz result on resume."""

    __tablename__ = "pending_quizzes"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    tool_use_id: Mapped[str] = mapped_column(String(64))
    quiz: Mapped[dict[str, Any]] = mapped_column(JSON)
    held_results: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
