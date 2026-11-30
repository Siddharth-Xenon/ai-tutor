"""One Tutor turn: store the User's message, run the loop, store each message.

Each message is stored as soon as it is complete, each in its own Unit of
Work: the User's message on receipt, every assistant response when its stream
finishes, and every round of tool results once all its tools have returned. A
failed request therefore leaves history at the last complete message.

Every run starts with tail repair (``app.services.agent.repair``), so a turn
cut short by Stop, a disconnect, a crash or ``max_tokens`` can always be
continued. A new User message after a failed turn is stored as a second
consecutive user-role message, which the API accepts (spike 05, Q1).
"""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import Database
from app.core.exceptions import ConversationNotFoundError
from app.core.ports import ApiMessage, ContentBlock, ModelClient
from app.repositories.concepts import ConceptRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.sources import SourceRepository
from app.services.agent.events import RunEvent
from app.services.agent.loop import AgentLoop
from app.services.agent.repair import tail_repair
from app.services.agent.spec import AgentSpec
from app.services.agent.tool import ToolRegistry
from app.services.agent.usage import RequestMetadata
from app.services.tutor.context import (
    CONTEXT_ROLE,
    context_snapshot,
    to_api_history,
)
from app.services.tutor.conversations import title_from_message
from app.services.tutor.specs import tutor_spec


class TutorTurn:
    def __init__(
        self,
        database: Database,
        model_client: ModelClient,
        settings: Settings,
        tools: ToolRegistry,
    ) -> None:
        self._database = database
        self._loop = AgentLoop(model_client, settings.prices)
        self._spec: AgentSpec = tutor_spec(settings, tools)
        self._context_max_concepts = settings.context_max_concepts

    async def start(self, conversation_id: str, text: str) -> AsyncIterator[RunEvent]:
        """Store the User's message now, then return the reply's event stream.

        Raises ``ConversationNotFoundError`` before anything streams, so the
        caller can answer with a plain 404.
        """
        history = await self._prepare(conversation_id, text)
        return self._run(conversation_id, history)

    async def retry(self, conversation_id: str) -> AsyncIterator[RunEvent]:
        """Re-run from stored history, adding no message (after tail repair).

        Raises ``ConversationNotFoundError`` before anything streams.
        """
        history = await self._prepare(conversation_id, None)
        return self._run(conversation_id, history)

    def _run(
        self, conversation_id: str, history: list[ApiMessage]
    ) -> AsyncIterator[RunEvent]:
        return self._loop.run(
            self._spec, history, _ConversationSink(self._database, conversation_id)
        )

    async def _prepare(
        self, conversation_id: str, text: str | None
    ) -> list[ApiMessage]:
        """In one Unit of Work: tail-repair the history, store the User's
        message if there is one, and return the history to run from."""
        async with self._database.unit_of_work() as session:
            repository = ConversationRepository(session)
            conversation = await repository.get(conversation_id)
            if conversation is None:
                raise ConversationNotFoundError(conversation_id)
            stored = [
                {"role": m.role, "content": m.content}
                for m in await repository.messages(conversation_id)
            ]
            # Context messages are user-side and hold no tool results, so
            # tail repair ignores them.
            repair = tail_repair(stored)
            if repair:
                await repository.add_message(conversation_id, "user", repair)
            if text is not None:
                if not stored:
                    conversation.title = title_from_message(text)
                await repository.add_message(
                    conversation_id, "user", [{"type": "text", "text": text}]
                )
                # Only a new User message gets a context message; a retry
                # re-runs the stored history and must not add one.
                await self._add_context_if_changed(session, repository, conversation_id)
            return to_api_history(
                [
                    {"role": m.role, "content": m.content}
                    for m in await repository.messages(conversation_id)
                ]
            )

    async def _add_context_if_changed(
        self,
        session: AsyncSession,
        repository: ConversationRepository,
        conversation_id: str,
    ) -> None:
        """Store a context message when the User's state differs from the last
        one sent here. Old ones stay untouched: editing history would break the
        prompt cache and the thinking blocks that follow them."""
        concepts = await ConceptRepository(session).most_recently_touched(
            self._context_max_concepts
        )
        sources = await SourceRepository(session).ready_filenames()
        snapshot = context_snapshot(
            ((c.display_name, c.mastery) for c in concepts), sources
        )
        if snapshot is None:
            return
        last = await repository.last_message_with_role(conversation_id, CONTEXT_ROLE)
        if last is not None and last.content[0].get("text") == snapshot:
            return
        await repository.add_message(
            conversation_id, CONTEXT_ROLE, [{"type": "text", "text": snapshot}]
        )


class _ConversationSink:
    """Appends each completed message to one Conversation."""

    def __init__(self, database: Database, conversation_id: str) -> None:
        self._database = database
        self._conversation_id = conversation_id

    async def assistant(
        self, content: list[ContentBlock], metadata: RequestMetadata
    ) -> None:
        async with self._database.unit_of_work() as session:
            await ConversationRepository(session).add_message(
                self._conversation_id,
                "assistant",
                content,
                model=metadata.model,
                usage=metadata.usage,
                stop_reason=metadata.stop_reason,
                time_to_first_token_ms=metadata.time_to_first_token_ms,
                total_ms=metadata.total_ms,
                cost_usd=metadata.cost_usd,
            )

    async def tool_results(self, content: list[ContentBlock]) -> None:
        async with self._database.unit_of_work() as session:
            await ConversationRepository(session).add_message(
                self._conversation_id, "user", content
            )
