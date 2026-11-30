"""One Tutor turn: store the User's message, stream the reply, store it.

Each message is stored as soon as it is complete, each in its own Unit of
Work: the User's message on receipt, the assistant response when its stream
finishes. A failed request therefore leaves history at the last complete
message.
"""

import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from app.core.config import Settings
from app.core.database import Database
from app.core.exceptions import ConversationNotFoundError
from app.core.ports import ApiMessage, ModelClient, ModelRequest, ModelResponse
from app.repositories.conversations import ConversationRepository
from app.services.agent.events import (
    ErrorEvent,
    RunEvent,
    TextDeltaEvent,
    TurnEndEvent,
)
from app.services.agent.usage import RequestMetadata, cost_usd
from app.services.tutor.conversations import title_from_message
from app.services.tutor.specs import load_prompt

logger = logging.getLogger(__name__)

MODEL_FAILED = "The Tutor could not reply. Try again."


class TutorTurn:
    def __init__(
        self, database: Database, model_client: ModelClient, settings: Settings
    ) -> None:
        self._database = database
        self._model = model_client
        self._settings = settings

    async def start(self, conversation_id: str, text: str) -> AsyncIterator[RunEvent]:
        """Store the User's message now, then return the reply's event stream.

        Raises ``ConversationNotFoundError`` before anything streams, so the
        caller can answer with a plain 404.
        """
        history = await self._store_user_message(conversation_id, text)
        return self._reply(conversation_id, history)

    async def _store_user_message(
        self, conversation_id: str, text: str
    ) -> list[ApiMessage]:
        async with self._database.unit_of_work() as session:
            repository = ConversationRepository(session)
            conversation = await repository.get(conversation_id)
            if conversation is None:
                raise ConversationNotFoundError(conversation_id)
            if not await repository.has_messages(conversation_id):
                conversation.title = title_from_message(text)
            await repository.add_message(
                conversation_id, "user", [{"type": "text", "text": text}]
            )
            return [
                {"role": m.role, "content": m.content}
                for m in await repository.messages(conversation_id)
            ]

    async def _reply(
        self, conversation_id: str, history: list[ApiMessage]
    ) -> AsyncIterator[RunEvent]:
        settings = self._settings
        request = ModelRequest(
            model=settings.tutor_model,
            effort=settings.tutor_effort,
            system=load_prompt("tutor"),
            messages=history,
            max_tokens=settings.tutor_max_tokens,
        )
        started = time.perf_counter()
        first_token: float | None = None
        response: ModelResponse | None = None
        try:
            async for event in self._model.stream(request):
                if first_token is None:
                    first_token = time.perf_counter()
                if isinstance(event, ModelResponse):
                    response = event
                else:
                    yield TextDeltaEvent(event.text)
        except Exception:
            logger.exception("Model request failed for %s", conversation_id)
            yield ErrorEvent(MODEL_FAILED)
            return
        if response is None:
            logger.error("Model stream ended without a response")
            yield ErrorEvent(MODEL_FAILED)
            return

        finished = time.perf_counter()
        metadata = RequestMetadata(
            model=response.model,
            usage=response.usage,
            stop_reason=response.stop_reason,
            time_to_first_token_ms=_ms(started, first_token or finished),
            total_ms=_ms(started, finished),
            cost_usd=cost_usd(response.usage, settings.prices.get(response.model)),
        )
        await self._store_assistant(conversation_id, response.content, metadata)
        yield TurnEndEvent(response.stop_reason)

    async def _store_assistant(
        self,
        conversation_id: str,
        content: list[dict[str, Any]],
        metadata: RequestMetadata,
    ) -> None:
        async with self._database.unit_of_work() as session:
            await ConversationRepository(session).add_message(
                conversation_id,
                "assistant",
                content,
                model=metadata.model,
                usage=metadata.usage,
                stop_reason=metadata.stop_reason,
                time_to_first_token_ms=metadata.time_to_first_token_ms,
                total_ms=metadata.total_ms,
                cost_usd=metadata.cost_usd,
            )


def _ms(start: float, end: float) -> int:
    return round((end - start) * 1000)
