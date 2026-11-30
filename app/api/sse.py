"""SSE encoding of run events."""

from collections.abc import AsyncIterator

from pydantic import BaseModel

from app.schemas.events import (
    ContextMessagePayload,
    ErrorPayload,
    NoticePayload,
    QuizPendingPayload,
    ServerToolPayload,
    SubagentEndPayload,
    SubagentStartPayload,
    TextDeltaPayload,
    ThinkingSummaryPayload,
    ToolCallPayload,
    ToolResultPayload,
    TurnEndPayload,
    UsagePayload,
)
from app.services.agent.events import (
    ErrorEvent,
    NoticeEvent,
    PausedEvent,
    ServerToolEvent,
    SubagentEndEvent,
    SubagentStartEvent,
    TextDeltaEvent,
    ThinkingSummaryEvent,
    ToolCallEvent,
    ToolResultEvent,
    TurnEndEvent,
    UsageEvent,
)
from app.services.tutor.context import ContextMessageEvent
from app.services.tutor.quiz import QuizPendingEvent
from app.services.tutor.turn import TutorEvent


def _payload(event: TutorEvent) -> BaseModel:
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
        case UsageEvent() as usage:
            return UsagePayload(
                run_id=usage.run_id,
                model=usage.model,
                usage=usage.usage,
                time_to_first_token_ms=usage.time_to_first_token_ms,
                total_ms=usage.total_ms,
                cost_usd=usage.cost_usd,
            )
        case ErrorEvent(message=message, run_id=run_id):
            return ErrorPayload(run_id=run_id, message=message)
        case SubagentStartEvent(run_id=run_id, agent=agent, parent_tool_use_id=parent):
            return SubagentStartPayload(
                run_id=run_id, agent=agent, parent_tool_use_id=parent
            )
        case SubagentEndEvent(run_id=run_id, status=status):
            # The result stays on the server; the Tutor gets it via the Quiz.
            return SubagentEndPayload(run_id=run_id, status=status)
        case PausedEvent():
            # The Tutor maps its pause to QuizPendingEvent, redacted, first.
            raise ValueError("A raw pause must not reach the browser")
        case ContextMessageEvent(text=text, run_id=run_id):
            return ContextMessagePayload(run_id=run_id, text=text)
        case QuizPendingEvent(tool_use_id=tool_use_id, quiz=quiz, run_id=run_id):
            return QuizPendingPayload(
                run_id=run_id,
                tool_use_id=tool_use_id,
                concept=quiz.get("concept"),
                questions=quiz.get("questions"),
            )


def encode(event: TutorEvent) -> str:
    return f"event: {event.name}\ndata: {_payload(event).model_dump_json()}\n\n"


async def sse_stream(events: AsyncIterator[TutorEvent]) -> AsyncIterator[str]:
    async for event in events:
        yield encode(event)
