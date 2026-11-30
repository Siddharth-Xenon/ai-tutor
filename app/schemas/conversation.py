"""Ingress and egress shapes for Conversations."""

from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.quiz import QuizOut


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
    quiz: QuizOut


class UsageTotalsOut(BaseModel):
    """Sums over a run's requests. ``total_ms`` is model time summed;
    ``time_to_first_token_ms`` is the first request's."""

    model_config = ConfigDict(from_attributes=True)

    input_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int
    output_tokens: int
    time_to_first_token_ms: int
    total_ms: int
    cost_usd: float | None
    requests: int


class AgentRunOut(BaseModel):
    """A Subagent run, nested in the Trace under ``parent_tool_use_id``."""

    model_config = ConfigDict(from_attributes=True)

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
    requests: list[RequestMetadataOut]
    totals: UsageTotalsOut


class VisualOut(BaseModel):
    """A Visual, shown as a card at its ``visualize`` call. ``document`` is the
    framed page for a sandboxed iframe's ``srcdoc`` (ADR-0010)."""

    model_config = ConfigDict(from_attributes=True)

    tool_use_id: str
    title: str
    caption: str
    document: str


class ReplyOut(BaseModel):
    """One reply in the Trace: what opened it, its messages, the results held
    while a Quiz was open, its nested runs, totals (the Tutor's own, and with
    the nested runs) and why it ended early."""

    model_config = ConfigDict(from_attributes=True)

    opened_by: int | None
    quiz_tool_use_id: str | None
    steps: list[int]
    held: list[dict[str, Any]]
    runs: list[str]
    tutor: UsageTotalsOut
    totals: UsageTotalsOut
    notice: str | None = Field(
        description="Why the reply ended early: stopped or tool_round_cap. "
        "max_tokens and refusal are on the stored response's stop_reason."
    )


class ConversationDetailOut(ConversationOut):
    messages: list[MessageOut]
    pending_quiz: PendingQuizOut | None
    agent_runs: list[AgentRunOut]
    visuals: list[VisualOut]
    replies: list[ReplyOut]


class QuizAnswerIn(BaseModel):
    """One answer: an option index, or free text where the question allows it."""

    option: int | None = Field(
        default=None, ge=0, le=9, description="Index of the chosen option."
    )
    text: str | None = Field(default=None, min_length=1, max_length=4000)

    @model_validator(mode="after")
    def option_or_text(self) -> Self:
        if (self.option is None) == (self.text is None or not self.text.strip()):
            raise ValueError("Send an option or a non-blank text, not both.")
        return self

    @property
    def value(self) -> int | str:
        return self.option if self.option is not None else (self.text or "")


class AnswerQuiz(BaseModel):
    """Answer every question of the pending Quiz, or skip it."""

    tool_use_id: str = Field(min_length=1, max_length=64)
    skipped: bool = False
    answers: list[QuizAnswerIn] = Field(
        default_factory=list[QuizAnswerIn], max_length=3
    )

    @model_validator(mode="after")
    def answers_or_skip(self) -> Self:
        if self.skipped == bool(self.answers):
            raise ValueError("Send answers, or skipped: true, not both.")
        return self
