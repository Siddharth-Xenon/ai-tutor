"""Ingress and egress shapes for Conversations."""

from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SendMessage(BaseModel):
    text: str = Field(min_length=1, max_length=50_000)

    @field_validator("text")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message must not be blank.")
        return value


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    created_at: datetime


class RequestMetadataOut(BaseModel):
    model: str
    usage: dict[str, int]
    stop_reason: str | None
    time_to_first_token_ms: int
    total_ms: int
    cost_usd: float | None


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: list[dict[str, Any]]
    created_at: datetime
    request: RequestMetadataOut | None


class PendingQuizOut(BaseModel):
    """The Quiz waiting for an answer, without its answer key."""

    model_config = ConfigDict(from_attributes=True)

    tool_use_id: str
    quiz: dict[str, Any]


class ConversationDetailOut(ConversationOut):
    messages: list[MessageOut]
    pending_quiz: PendingQuizOut | None


class OptionAnswer(BaseModel):
    option: int = Field(ge=0, le=9, description="Index of the chosen option.")


class AnswerQuiz(BaseModel):
    """Answer every question of the pending Quiz, or skip it."""

    tool_use_id: str = Field(min_length=1, max_length=64)
    skipped: bool = False
    answers: list[OptionAnswer] = Field(
        default_factory=list[OptionAnswer], max_length=3
    )

    @model_validator(mode="after")
    def answers_or_skip(self) -> Self:
        if self.skipped == bool(self.answers):
            raise ValueError("Send answers, or skipped: true, not both.")
        return self
