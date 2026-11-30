"""Concept and LearningEvent. Mastery changes only through Learning Events."""

from datetime import datetime
from typing import Literal

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.utils.clock import utc_now

type Mastery = Literal["unseen", "introduced", "practicing", "mastered"]


class Concept(Base):
    """``key`` is the normalized name; ``display_name`` the first spelling seen."""

    __tablename__ = "concepts"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200))
    mastery: Mapped[Mastery] = mapped_column(String(16), default="unseen")
    streak: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class LearningEvent(Base):
    """One recorded fact about a Concept.

    ``kind`` is ``explained`` or ``answer``; ``origin`` is ``tutor``,
    ``answer_key`` or ``grader``. ``tool_use_id`` links it to the call it came
    from.
    """

    __tablename__ = "learning_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    concept_key: Mapped[str] = mapped_column(
        ForeignKey("concepts.key", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    correct: Mapped[bool | None] = mapped_column(Boolean, default=None)
    origin: Mapped[str] = mapped_column(String(16))
    tool_use_id: Mapped[str | None] = mapped_column(String(64), default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )
