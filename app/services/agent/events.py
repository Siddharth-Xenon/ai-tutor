"""Run events, each tagged with a ``run_id`` (``None`` for the Tutor)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TextDeltaEvent:
    text: str
    run_id: str | None = None
    name: str = "text_delta"


@dataclass(frozen=True, slots=True)
class TurnEndEvent:
    stop_reason: str | None
    run_id: str | None = None
    name: str = "turn_end"


@dataclass(frozen=True, slots=True)
class ErrorEvent:
    """A failure the User sees. ``message`` is safe to show: never raw internals."""

    message: str
    run_id: str | None = None
    name: str = "error"


type RunEvent = TextDeltaEvent | TurnEndEvent | ErrorEvent
