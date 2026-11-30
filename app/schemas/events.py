"""SSE event payloads. Every event carries a ``run_id`` (null for the Tutor)."""

from pydantic import BaseModel


class TextDeltaPayload(BaseModel):
    run_id: str | None
    text: str


class TurnEndPayload(BaseModel):
    run_id: str | None
    stop_reason: str | None


class ErrorPayload(BaseModel):
    run_id: str | None
    message: str
