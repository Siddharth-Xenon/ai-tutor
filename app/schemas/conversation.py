"""Ingress and egress shapes for Conversations."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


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


class ConversationDetailOut(ConversationOut):
    messages: list[MessageOut]
