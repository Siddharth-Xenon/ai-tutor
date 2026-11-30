"""SSE encoding of run events."""

from collections.abc import AsyncIterator

from pydantic import BaseModel

from app.schemas.events import ErrorPayload, TextDeltaPayload, TurnEndPayload
from app.services.agent.events import (
    ErrorEvent,
    RunEvent,
    TextDeltaEvent,
    TurnEndEvent,
)


def _payload(event: RunEvent) -> BaseModel:
    match event:
        case TextDeltaEvent(text=text, run_id=run_id):
            return TextDeltaPayload(run_id=run_id, text=text)
        case TurnEndEvent(stop_reason=stop_reason, run_id=run_id):
            return TurnEndPayload(run_id=run_id, stop_reason=stop_reason)
        case ErrorEvent(message=message, run_id=run_id):
            return ErrorPayload(run_id=run_id, message=message)


def encode(event: RunEvent) -> str:
    return f"event: {event.name}\ndata: {_payload(event).model_dump_json()}\n\n"


async def sse_stream(events: AsyncIterator[RunEvent]) -> AsyncIterator[str]:
    async for event in events:
        yield encode(event)
