"""Egress shapes for demo mode."""

from pydantic import BaseModel, ConfigDict


class DemoStatusOut(BaseModel):
    enabled: bool


class PlaybackStepOut(BaseModel):
    """``message``: send ``text``. ``quiz``: answer with ``answers``
    (option index or free text; ``None`` = skipped)."""

    model_config = ConfigDict(from_attributes=True)

    kind: str
    text: str | None
    answers: list[int | str] | None


class PlaybackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    conversation_id: str
    steps: list[PlaybackStepOut]
