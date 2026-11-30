"""Conversation endpoints: create, list, reopen, send a message (SSE)."""

from collections.abc import AsyncIterator

from fastapi import APIRouter, status
from fastapi.responses import StreamingResponse

from app.api.deps import ConversationsDep, TutorTurnDep
from app.api.sse import sse_stream
from app.schemas.conversation import (
    AnswerQuiz,
    ConversationDetailOut,
    ConversationOut,
    SendMessage,
)
from app.services.tutor.turn import TutorEvent

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def create_conversation(conversations: ConversationsDep) -> ConversationOut:
    return ConversationOut.model_validate(await conversations.create())


@router.get("", response_model=list[ConversationOut], status_code=status.HTTP_200_OK)
async def list_conversations(
    conversations: ConversationsDep,
) -> list[ConversationOut]:
    return [ConversationOut.model_validate(c) for c in await conversations.list_all()]


@router.get(
    "/{conversation_id}",
    response_model=ConversationDetailOut,
    status_code=status.HTTP_200_OK,
)
async def get_conversation(
    conversation_id: str, conversations: ConversationsDep
) -> ConversationDetailOut:
    return ConversationDetailOut.model_validate(
        await conversations.get(conversation_id), from_attributes=True
    )


@router.post(
    "/{conversation_id}/messages",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def send_message(
    conversation_id: str, body: SendMessage, turn: TutorTurnDep
) -> StreamingResponse:
    """Store the message, then stream the reply as SSE.

    An unknown Conversation fails with a JSON 404 before the stream opens.
    """
    return _event_stream(await turn.start(conversation_id, body.text))


@router.post(
    "/{conversation_id}/retry",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def retry_turn(conversation_id: str, turn: TutorTurnDep) -> StreamingResponse:
    """Re-run the last turn from stored history; adds no message. A turn that
    finished is a 409 (``nothing_to_retry``).

    Stop is not an endpoint: the client aborts its request, and the server
    treats that as a disconnect, which cancels the run at once.
    """
    return _event_stream(await turn.retry(conversation_id))


@router.post(
    "/{conversation_id}/quiz",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def answer_quiz(
    conversation_id: str, body: AnswerQuiz, turn: TutorTurnDep
) -> StreamingResponse:
    """Answer or skip the pending Quiz, then stream the resumed reply.

    Answers are checked before the stream opens: no pending Quiz with that id
    is a 409, an option that does not exist or free text where none is
    allowed a 422, and either leaves the Quiz pending. Free-text answers are
    graded by Grader runs streamed first.
    """
    answers = None if body.skipped else [a.value for a in body.answers]
    return _event_stream(
        await turn.answer_quiz(conversation_id, body.tool_use_id, answers)
    )


def _event_stream(events: AsyncIterator[TutorEvent]) -> StreamingResponse:
    return StreamingResponse(
        sse_stream(events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
