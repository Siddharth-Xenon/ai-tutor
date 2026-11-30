"""SSE encoding of run events."""

from collections.abc import AsyncIterator

from pydantic import BaseModel

from app.schemas.events import (
    ErrorPayload,
    NoticePayload,
    ServerToolPayload,
    TextDeltaPayload,
    ThinkingSummaryPayload,
    ToolCallPayload,
    ToolResultPayload,
    TurnEndPayload,
)
from app.services.agent.events import (
    ErrorEvent,
    NoticeEvent,
    RunEvent,
    ServerToolEvent,
    TextDeltaEvent,
    ThinkingSummaryEvent,
    ToolCallEvent,
    ToolResultEvent,
    TurnEndEvent,
)


def _payload(event: RunEvent) -> BaseModel:
    match event:
        case TextDeltaEvent(text=text, run_id=run_id):
            return TextDeltaPayload(run_id=run_id, text=text)
        case ThinkingSummaryEvent(text=text, run_id=run_id):
            return ThinkingSummaryPayload(run_id=run_id, text=text)
        case ToolCallEvent(id=id_, tool=tool, input=tool_input, run_id=run_id):
            return ToolCallPayload(run_id=run_id, id=id_, name=tool, input=tool_input)
        case ToolResultEvent(
            tool_use_id=tool_use_id, content=content, is_error=is_error, run_id=run_id
        ):
            return ToolResultPayload(
                run_id=run_id,
                tool_use_id=tool_use_id,
                content=content,
                is_error=is_error,
            )
        case ServerToolEvent(
            id=id_, tool=tool, input=tool_input, results=results, run_id=run_id
        ):
            return ServerToolPayload(
                run_id=run_id, id=id_, name=tool, input=tool_input, results=results
            )
        case NoticeEvent(kind=kind, message=message, run_id=run_id):
            return NoticePayload(run_id=run_id, kind=kind, message=message)
        case TurnEndEvent(stop_reason=stop_reason, run_id=run_id):
            return TurnEndPayload(run_id=run_id, stop_reason=stop_reason)
        case ErrorEvent(message=message, run_id=run_id):
            return ErrorPayload(run_id=run_id, message=message)


def encode(event: RunEvent) -> str:
    return f"event: {event.name}\ndata: {_payload(event).model_dump_json()}\n\n"


async def sse_stream(events: AsyncIterator[RunEvent]) -> AsyncIterator[str]:
    async for event in events:
        yield encode(event)
