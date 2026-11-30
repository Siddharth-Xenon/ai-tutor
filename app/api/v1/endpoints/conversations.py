"""Conversation endpoints: create, list, reopen, send a message (SSE)."""

from fastapi import APIRouter, status
from fastapi.responses import StreamingResponse

from app.api.deps import ConversationsDep, TutorTurnDep
from app.api.sse import sse_stream
from app.schemas.conversation import (
    ConversationDetailOut,
    ConversationOut,
    SendMessage,
)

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
    events = await turn.start(conversation_id, body.text)
    return StreamingResponse(
        sse_stream(events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
