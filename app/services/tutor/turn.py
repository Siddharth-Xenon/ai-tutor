"""One Tutor turn: store the User's message, run the loop, store each message.

Each message is stored as soon as it is complete, each in its own Unit of
Work: the User's message on receipt, every assistant response when its stream
finishes, and every round of tool results once all its tools have returned. A
failed request therefore leaves history at the last complete message.

Every run starts with tail repair (``app.services.agent.repair``), so a turn
cut short by Stop, a disconnect, a crash or ``max_tokens`` can always be
continued. A new User message after a failed turn is stored as a second
consecutive user-role message, which the API accepts (spike 05, Q1).

Each turn is one trace (ADR-0008) in the Conversation's session: the Tutor's
run, any Grader runs and the Researcher runs its tools start all nest in it.
"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Sequence
from contextlib import aclosing
from dataclasses import replace
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import Database
from app.core.exceptions import (
    ConversationNotFoundError,
    NoPendingQuizError,
    NothingToRetryError,
    QuizPendingError,
)
from app.core.ports import ApiMessage, ContentBlock, ModelClient, Span, Tracer
from app.models.conversation import Message
from app.repositories.agent_runs import AgentRunRepository
from app.repositories.concepts import ConceptRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.quizzes import PendingQuizRepository
from app.repositories.sources import SourceRepository
from app.services.agent.events import (
    NoticeEvent,
    NoticeKind,
    PausedEvent,
    RunStatus,
    SubagentEndEvent,
    SubagentEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from app.services.agent.loop import AgentLoop
from app.services.agent.repair import tail_repair
from app.services.agent.spec import AgentSpec
from app.services.agent.subagent import SubagentRunner, merge
from app.services.agent.tool import ToolRegistry
from app.services.agent.tracing import NOOP_TRACER, RunObserver
from app.services.agent.usage import RequestMetadata, to_json
from app.services.learning.grader import Grader, GradeVerdict, verdict_of
from app.services.learning.quiz import (
    AskQuizInput,
    QuizAnswer,
    check_answers,
    free_text_briefs,
    resolve_quiz,
)
from app.services.tutor.context import (
    CONTEXT_ROLE,
    ContextMessageEvent,
    context_snapshot,
    to_api_history,
)
from app.services.tutor.conversations import api_messages, title_from_message
from app.services.tutor.quiz import ASK_QUIZ, QuizPendingEvent, redact
from app.services.tutor.specs import tutor_spec
from app.services.tutor.visuals import ReplyVisual, current_reply_visual, visualized
from app.utils.shield import finish_shielded

type TutorEvent = SubagentEvent | QuizPendingEvent | ContextMessageEvent


class TutorTurn:
    def __init__(
        self,
        database: Database,
        model_client: ModelClient,
        settings: Settings,
        tools: ToolRegistry,
        tracer: Tracer = NOOP_TRACER,
    ) -> None:
        self._database = database
        self._tracer = tracer
        self._loop = AgentLoop(model_client, settings.prices, tracer)
        self._spec: AgentSpec = tutor_spec(settings, tools)
        self._grader = Grader(SubagentRunner(self._loop), settings)
        self._context_max_concepts = settings.context_max_concepts

    async def start(self, conversation_id: str, text: str) -> AsyncIterator[TutorEvent]:
        """Store the User's message now, then return the reply's event stream.

        Raises ``ConversationNotFoundError`` or ``QuizPendingError`` before
        anything streams, so the caller can answer with a plain 404 or 409.
        """
        history, context = await self._prepare(conversation_id, text)
        return self._traced(
            "tutor-turn",
            conversation_id,
            text,
            lambda span: self._run(conversation_id, history, span, context),
        )

    async def retry(self, conversation_id: str) -> AsyncIterator[TutorEvent]:
        """Re-run from stored history, adding no message (after tail repair).

        Only an unfinished turn can be retried: one whose tail is a user-role
        message, unanswered tool calls or a ``pause_turn`` reply. Raises
        ``ConversationNotFoundError``, ``QuizPendingError`` or
        ``NothingToRetryError`` before anything streams.
        """
        history, _ = await self._prepare(conversation_id, None)
        return self._traced(
            "retry-turn",
            conversation_id,
            None,
            lambda span: self._run(conversation_id, history, span),
        )

    async def answer_quiz(
        self,
        conversation_id: str,
        tool_use_id: str,
        answers: list[QuizAnswer] | None,
    ) -> AsyncIterator[TutorEvent]:
        """Grade the pending Quiz (``answers=None`` skips it) and resume.

        Answers are checked before anything streams. With no free-text answer,
        grades, Learning Events, the resume message and clearing the pending
        Quiz commit in one Unit of Work before the stream opens. Free-text
        answers first stream their concurrent Grader runs; the same Unit of
        Work follows once all have ended. A failure or Stop before it commits
        leaves the Quiz pending.
        """
        async with self._database.unit_of_work() as session:
            repository = ConversationRepository(session)
            if await repository.get(conversation_id) is None:
                raise ConversationNotFoundError(conversation_id)
            pending = await PendingQuizRepository(session).get(conversation_id)
            if pending is None or pending.tool_use_id != tool_use_id:
                raise NoPendingQuizError()
            briefs: dict[int, str] = {}
            if answers is not None:
                quiz = AskQuizInput.model_validate(pending.quiz)
                check_answers(quiz, answers)
                briefs = free_text_briefs(quiz, answers)
            submitted = answers if answers is not None else "skipped"
            if not briefs:
                result = await resolve_quiz(session, pending, answers)
                history = await self._history(repository, conversation_id)
                return self._traced(
                    "answer-quiz",
                    conversation_id,
                    submitted,
                    lambda span: self._resume(
                        conversation_id, tool_use_id, result, history, span
                    ),
                )
        assert answers is not None
        return self._traced(
            "answer-quiz",
            conversation_id,
            submitted,
            lambda span: self._grade_and_resume(
                conversation_id, tool_use_id, answers, briefs, span
            ),
        )

    async def _traced(
        self,
        name: str,
        conversation_id: str,
        user_input: object,
        body: Callable[[Span], AsyncGenerator[TutorEvent]],
    ) -> AsyncIterator[TutorEvent]:
        """Stream ``body`` inside a new trace. The trace opens on the first
        read, so a stream that is never read leaves no trace."""
        root = self._tracer.trace(name, session_id=conversation_id, input=user_input)
        observer = RunObserver()
        try:
            async with aclosing(body(root)) as events:
                async for event in events:
                    observer.observe(event)
                    yield event
        except BaseException as exc:
            observer.interrupted(exc)
            if isinstance(exc, asyncio.CancelledError | GeneratorExit):
                # Stop or a disconnect: the reload shows the notice too.
                await finish_shielded(self._record_notice(conversation_id, "stopped"))
            raise
        finally:
            root.end(
                output=observer.reply,
                error=observer.error,
                metadata=observer.metadata,
            )

    async def _grade_and_resume(
        self,
        conversation_id: str,
        tool_use_id: str,
        answers: list[QuizAnswer],
        briefs: dict[int, str],
        span: Span,
    ) -> AsyncGenerator[TutorEvent]:
        store = _AgentRunStore(self._database, conversation_id)
        verdicts: dict[int, GradeVerdict | None] = {}

        async def graded(index: int, brief: str) -> AsyncIterator[SubagentEvent]:
            async for event in self._grader.run(store, tool_use_id, brief, span):
                if isinstance(event, SubagentEndEvent):
                    verdicts[index] = verdict_of(event)
                yield event

        async for event in merge([graded(i, b) for i, b in briefs.items()]):
            yield event

        async with self._database.unit_of_work() as session:
            repository = ConversationRepository(session)
            pending = await PendingQuizRepository(session).get(conversation_id)
            if pending is None or pending.tool_use_id != tool_use_id:
                raise NoPendingQuizError()
            result = await resolve_quiz(session, pending, answers, verdicts)
            history = await self._history(repository, conversation_id)
        resumed = self._resume(conversation_id, tool_use_id, result, history, span)
        async for event in resumed:
            yield event

    async def _resume(
        self,
        conversation_id: str,
        tool_use_id: str,
        result: dict[str, Any],
        history: list[ApiMessage],
        span: Span,
    ) -> AsyncGenerator[TutorEvent]:
        yield ToolResultEvent(tool_use_id, result, is_error=False)
        async for event in self._run(conversation_id, history, span):
            yield event

    async def _run(
        self,
        conversation_id: str,
        history: list[ApiMessage],
        span: Span,
        context: str | None = None,
    ) -> AsyncGenerator[TutorEvent]:
        """The loop's events, with the answer key removed from the Quiz, after
        the context message this turn stored, if any.

        Each run continues a reply or starts one, so it gets the reply's
        one-Visual gate, already claimed when the reply so far (before a Quiz
        pause or a failure) made its ``visualize`` call. Set here, in the
        consuming task's context, it reaches every tool call the loop gathers.
        """
        current_reply_visual.set(ReplyVisual(claimed=visualized(history)))
        if context is not None:
            yield ContextMessageEvent(context)
        events = self._loop.run(
            self._spec,
            history,
            _ConversationSink(self._database, conversation_id),
            _AgentRunStore(self._database, conversation_id),
            span,
        )
        async for event in events:
            if isinstance(event, ToolCallEvent) and event.tool == ASK_QUIZ:
                yield replace(event, input=redact(event.input))
            elif isinstance(event, PausedEvent):
                yield QuizPendingEvent(event.tool_use_id, redact(event.input))
            else:
                if (
                    isinstance(event, NoticeEvent)
                    and event.run_id is None
                    and event.kind == "tool_round_cap"
                ):
                    # No stored message says so (max_tokens and refusal are
                    # the response's stop reason): record it for the reload.
                    await self._record_notice(conversation_id, event.kind)
                yield event

    async def _record_notice(self, conversation_id: str, kind: NoticeKind) -> None:
        """Record why the reply ended. Not while a Quiz waits: a Stop during
        grading leaves the Quiz to answer again, and the reply that asked it
        did not end that way."""
        async with self._database.unit_of_work() as session:
            if await PendingQuizRepository(session).get(conversation_id) is None:
                await ConversationRepository(session).add_notice(conversation_id, kind)

    @staticmethod
    async def _history(
        repository: ConversationRepository, conversation_id: str
    ) -> list[ApiMessage]:
        return to_api_history(api_messages(await repository.messages(conversation_id)))

    async def _prepare(
        self, conversation_id: str, text: str | None
    ) -> tuple[list[ApiMessage], str | None]:
        """In one Unit of Work: tail-repair the history, store the User's
        message if there is one, and return the history to run from with the
        context message stored for it (``None`` when none was)."""
        async with self._database.unit_of_work() as session:
            repository = ConversationRepository(session)
            conversation = await repository.get(conversation_id)
            if conversation is None:
                raise ConversationNotFoundError(conversation_id)
            if await PendingQuizRepository(session).get(conversation_id) is not None:
                raise QuizPendingError()
            messages = await repository.messages(conversation_id)
            stored = api_messages(messages)
            # Context messages are user-side and hold no tool results, so
            # tail repair ignores them.
            repair = tail_repair(stored)
            if text is None and not repair and not _unfinished(messages):
                raise NothingToRetryError()
            if repair:
                await repository.add_message(conversation_id, "user", repair)
            context: str | None = None
            if text is not None:
                if not stored:
                    conversation.title = title_from_message(text)
                await repository.add_message(
                    conversation_id, "user", [{"type": "text", "text": text}]
                )
                # Only a new User message gets a context message; a retry
                # re-runs the stored history and must not add one.
                context = await self._add_context_if_changed(
                    session, repository, conversation_id
                )
            return await self._history(repository, conversation_id), context

    async def _add_context_if_changed(
        self,
        session: AsyncSession,
        repository: ConversationRepository,
        conversation_id: str,
    ) -> str | None:
        """Store a context message when the User's state differs from the last
        one sent here, and return its text. Old ones stay untouched: editing
        history would break the prompt cache and the thinking blocks that
        follow them."""
        concepts = await ConceptRepository(session).most_recently_touched(
            self._context_max_concepts
        )
        sources = await SourceRepository(session).ready_filenames()
        snapshot = context_snapshot(
            ((c.display_name, c.mastery) for c in concepts), sources
        )
        if snapshot is None:
            return None
        last = await repository.last_message_with_role(conversation_id, CONTEXT_ROLE)
        if last is not None and last.content[0].get("text") == snapshot:
            return None
        await repository.add_message(
            conversation_id, CONTEXT_ROLE, [{"type": "text", "text": snapshot}]
        )
        return snapshot


def _unfinished(messages: Sequence[Message]) -> bool:
    """Whether the stored tail is a turn that stopped before the Tutor's reply
    ended: a user-role message (the request failed or was dropped before a
    response completed) or a reply paused by a server tool (``pause_turn``),
    which continues by sending the history again. Unanswered tool calls are
    the third case; the caller sees those as a non-empty tail repair."""
    tail = next((m for m in reversed(messages) if m.role != CONTEXT_ROLE), None)
    if tail is None:
        return False
    return tail.role == "user" or tail.stop_reason == "pause_turn"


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

    async def pause(self, call: ContentBlock, held: list[ContentBlock]) -> None:
        """Save the pending Quiz: its call, full input and the held results."""
        async with self._database.unit_of_work() as session:
            await PendingQuizRepository(session).add(
                self._conversation_id, call["id"], call.get("input") or {}, held
            )


class _AgentRunStore:
    """Stores the agent runs started in one Conversation."""

    def __init__(self, database: Database, conversation_id: str) -> None:
        self._database = database
        self._conversation_id = conversation_id

    async def start(
        self, run_id: str, parent_tool_use_id: str, agent: str, model: str
    ) -> None:
        async with self._database.unit_of_work() as session:
            await AgentRunRepository(session).add(
                run_id, self._conversation_id, parent_tool_use_id, agent, model
            )

    async def add_message(
        self,
        run_id: str,
        role: str,
        content: list[ContentBlock],
        metadata: RequestMetadata | None,
    ) -> None:
        async with self._database.unit_of_work() as session:
            await AgentRunRepository(session).append_message(
                run_id,
                # An assistant message keeps its request's metadata, so the
                # Trace can show each request and the run's totals on reload.
                {"role": role, "content": content}
                | ({"request": to_json(metadata)} if metadata else {}),
                metadata.usage if metadata else None,
                metadata.cost_usd if metadata else None,
            )

    async def finish(self, run_id: str, status: RunStatus) -> None:
        async with self._database.unit_of_work() as session:
            await AgentRunRepository(session).finish(run_id, status)
