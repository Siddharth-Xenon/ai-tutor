"""SSE event payloads. Every event carries a ``run_id`` (null for the Tutor)."""

from typing import Any

from pydantic import BaseModel

from app.schemas.quiz import QuizQuestionOut


class TextDeltaPayload(BaseModel):
    run_id: str | None
    text: str


class ThinkingSummaryPayload(BaseModel):
    run_id: str | None
    text: str


class ToolCallPayload(BaseModel):
    run_id: str | None
    id: str
    name: str
    input: Any


class ToolResultPayload(BaseModel):
    run_id: str | None
    tool_use_id: str
    content: Any
    is_error: bool


class NoticePayload(BaseModel):
    run_id: str | None
    kind: str
    message: str


class TurnEndPayload(BaseModel):
    run_id: str | None
    stop_reason: str | None


class ErrorPayload(BaseModel):
    run_id: str | None
    message: str


class QuizPendingPayload(BaseModel):
    """The run paused on a Quiz. ``questions`` have no answer key."""

    run_id: str | None
    tool_use_id: str
    concept: str
    questions: list[QuizQuestionOut]


class ServerToolPayload(BaseModel):
    run_id: str | None
    id: str
    name: str
    input: Any
    results: Any


class SubagentStartPayload(BaseModel):
    run_id: str
    agent: str
    parent_tool_use_id: str


class SubagentEndPayload(BaseModel):
    run_id: str
    status: str


class ContextMessagePayload(BaseModel):
    """The context message stored for this turn: the User's state as the
    Tutor sees it."""

    run_id: str | None
    text: str


class UsagePayload(BaseModel):
    """One model request: tokens by bucket, timings and cost (null if unpriced)."""

    run_id: str | None
    model: str
    usage: dict[str, int]
    time_to_first_token_ms: int
    total_ms: int
    cost_usd: float | None
