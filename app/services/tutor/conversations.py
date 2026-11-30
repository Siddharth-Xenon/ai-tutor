"""Creating, listing and reopening Conversations."""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, cast

from app.core.database import Database
from app.core.exceptions import ConversationNotFoundError
from app.core.ports import ApiMessage
from app.models.agent_run import AgentRun
from app.models.conversation import Conversation, Message, ReplyNotice
from app.repositories.agent_runs import AgentRunRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.quizzes import PendingQuizRepository
from app.services.agent.events import NoticeKind
from app.services.agent.usage import (
    RequestMetadata,
    UsageTotals,
    from_json,
    totals,
)
from app.services.tutor.quiz import ASK_QUIZ, redact, redact_messages
from app.services.tutor.visuals import VISUALIZER, Visual, stored_visual

NEW_TITLE = "New conversation"
TITLE_MAX = 60


def title_from_message(text: str) -> str:
    """Collapse whitespace and cut to ``TITLE_MAX`` characters with an ellipsis."""
    flat = " ".join(text.split())
    if len(flat) <= TITLE_MAX:
        return flat
    return flat[: TITLE_MAX - 1].rstrip() + "…"


def api_messages(rows: Iterable[Message]) -> list[ApiMessage]:
    """Stored messages as ``{role, content}``, context messages included."""
    return [{"role": row.role, "content": row.content} for row in rows]


def request_metadata(row: Message) -> RequestMetadata | None:
    """The facts of the model request that produced ``row``; ``None`` for a
    message no request produced (the User's own)."""
    if row.model is None:
        return None
    return RequestMetadata(
        model=row.model,
        usage=row.usage or {},
        stop_reason=row.stop_reason,
        time_to_first_token_ms=row.time_to_first_token_ms or 0,
        total_ms=row.total_ms or 0,
        cost_usd=row.cost_usd,
    )


@dataclass(frozen=True, slots=True)
class ConversationSummary:
    id: str
    title: str
    created_at: datetime

    @classmethod
    def of(cls, row: Conversation) -> ConversationSummary:
        return cls(row.id, row.title, row.created_at)


@dataclass(frozen=True, slots=True)
class StoredMessage:
    id: int
    role: str
    content: list[dict[str, Any]]
    created_at: datetime
    request: RequestMetadata | None

    @classmethod
    def of(cls, row: Message) -> StoredMessage:
        return cls(row.id, row.role, row.content, row.created_at, request_metadata(row))


@dataclass(frozen=True, slots=True)
class AgentRunView:
    id: str
    parent_tool_use_id: str
    agent: str
    model: str
    status: str
    messages: list[dict[str, Any]]
    usage: dict[str, int]
    cost_usd: float | None
    started_at: datetime
    total_ms: int | None
    requests: list[RequestMetadata]
    totals: UsageTotals

    @classmethod
    def of(cls, row: AgentRun) -> AgentRunView:
        requests = [from_json(m["request"]) for m in row.messages if m.get("request")]
        return cls(
            row.id,
            row.parent_tool_use_id,
            row.agent,
            row.model,
            row.status,
            row.messages,
            row.usage,
            row.cost_usd,
            row.started_at,
            row.total_ms,
            requests,
            totals(requests),
        )


@dataclass(frozen=True, slots=True)
class NoticeView:
    """A recorded notice: why a reply ended, after which stored message."""

    after_message_id: int
    kind: NoticeKind

    @classmethod
    def of(cls, row: ReplyNotice) -> NoticeView:
        # The column is a plain string (models import no service types); only
        # ``TutorTurn._record_notice`` writes it, with a ``NoticeKind``.
        return cls(row.after_message_id, cast(NoticeKind, row.kind))


@dataclass(frozen=True, slots=True)
class ReplyView:
    """One reply as the Trace shows it, built here so reload is tested.

    A reply opens at the User's text message, or at the Quiz answer: the user
    message holding the ``ask_quiz`` result (``quiz_tool_use_id``). ``steps``
    are the ids of the messages after it, up to the next opener. ``held`` are
    the results held while a Quiz was open: they streamed with the reply that
    asked it, so they are listed there, read from the answer message or, while
    the Quiz waits, the pending Quiz. ``runs`` are the agent runs nested in
    the reply, in the order they ran; an answered Quiz's Grader runs belong to
    the reply that its answer opened. ``tutor`` sums the Tutor's own requests;
    ``totals`` adds the nested runs, in the order the requests streamed.
    """

    opened_by: int | None
    quiz_tool_use_id: str | None
    steps: list[int]
    held: list[dict[str, Any]]
    runs: list[str]
    tutor: UsageTotals
    totals: UsageTotals
    notice: NoticeKind | None


@dataclass(frozen=True, slots=True)
class ConversationDetail:
    id: str
    title: str
    created_at: datetime
    messages: Sequence[StoredMessage]
    pending_quiz: PendingQuizView | None
    agent_runs: Sequence[AgentRunView]
    visuals: Sequence[Visual]
    replies: Sequence[ReplyView]


def group_replies(
    messages: Sequence[StoredMessage],
    runs: Sequence[AgentRunView],
    pending_held: list[dict[str, Any]] | None = None,
    notices: Sequence[NoticeView] = (),
) -> list[ReplyView]:
    """Group stored messages into replies (see ``ReplyView``).

    A reply takes the last of ``notices`` recorded after one of its messages,
    unless a later response in the reply superseded it (a Retry after Stop):
    the notice says why the reply ended. A repair message stored after it
    does not count.
    """
    quizzes = {
        b["id"]
        for m in messages
        if m.role == "assistant"
        for b in m.content
        if b.get("type") == "tool_use" and b.get("name") == ASK_QUIZ
    }

    def quiz_answer(m: StoredMessage | None) -> dict[str, Any] | None:
        if m is None or m.role != "user":
            return None
        return next(
            (
                b
                for b in m.content
                if b.get("type") == "tool_result"
                and not b.get("is_error")
                and b.get("tool_use_id") in quizzes
            ),
            None,
        )

    def opens(m: StoredMessage) -> bool:
        return m.role == "user" and (
            any(b.get("type") == "text" for b in m.content)
            or quiz_answer(m) is not None
        )

    segments: list[tuple[StoredMessage | None, list[StoredMessage]]] = []
    for m in messages:
        if opens(m):
            segments.append((m, []))
        elif segments:
            segments[-1][1].append(m)
        else:
            segments.append((None, [m]))

    answered = {a["tool_use_id"] for o, _ in segments if (a := quiz_answer(o))}
    by_parent: dict[str, list[AgentRunView]] = {}
    for run in runs:
        by_parent.setdefault(run.parent_tool_use_id, []).append(run)

    replies: list[ReplyView] = []
    for i, (opener, steps) in enumerate(segments):
        answer = quiz_answer(opener)
        nested = list(by_parent.get(answer["tool_use_id"], [])) if answer else []
        requests = [r for run in nested for r in run.requests]
        for step in steps:
            if step.request is not None:
                requests.append(step.request)
            for b in step.content:
                if b.get("type") == "tool_use" and b["id"] not in answered:
                    for run in by_parent.get(b["id"], []):
                        nested.append(run)
                        requests.extend(run.requests)
        if i + 1 < len(segments):
            following = segments[i + 1][0]
            next_answer = quiz_answer(following)
            held = (
                [b for b in following.content if b is not next_answer]
                if following is not None and next_answer is not None
                else []
            )
        else:
            held = list(pending_held or [])
        ids = {s.id for s in steps}
        if opener is not None:
            ids.add(opener.id)
        notice: NoticeKind | None = next(
            (
                n.kind
                for n in reversed(notices)
                if n.after_message_id in ids
                and not any(
                    s.role == "assistant" and s.id > n.after_message_id for s in steps
                )
            ),
            None,
        )
        replies.append(
            ReplyView(
                opened_by=opener.id if opener is not None else None,
                quiz_tool_use_id=answer["tool_use_id"] if answer else None,
                steps=[s.id for s in steps],
                held=held,
                runs=[run.id for run in nested],
                tutor=totals([s.request for s in steps if s.request is not None]),
                totals=totals(requests),
                notice=notice,
            )
        )
    return replies


@dataclass(frozen=True, slots=True)
class PendingQuizView:
    """A pending Quiz as the browser may see it: no answer key."""

    tool_use_id: str
    quiz: Any


def visuals_of(runs: Sequence[AgentRunView]) -> list[Visual]:
    """The Visuals of completed Visualizer runs, in run order, so a reloaded
    Conversation shows them without the browser parsing run messages."""
    visuals = (
        stored_visual(r.parent_tool_use_id, r.messages)
        for r in runs
        if r.agent == VISUALIZER and r.status == "completed"
    )
    return [v for v in visuals if v is not None]


class ConversationService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def create(self) -> ConversationSummary:
        async with self._database.unit_of_work() as session:
            # uuid7 is time-ordered, so it breaks created_at ties in order.
            row = await ConversationRepository(session).add(
                str(uuid.uuid7()), NEW_TITLE
            )
            return ConversationSummary.of(row)

    async def list_all(self) -> list[ConversationSummary]:
        async with self._database.unit_of_work() as session:
            rows = await ConversationRepository(session).list_newest_first()
            return [ConversationSummary.of(r) for r in rows]

    async def get(self, conversation_id: str) -> ConversationDetail:
        async with self._database.unit_of_work() as session:
            repository = ConversationRepository(session)
            row = await repository.get(conversation_id)
            if row is None:
                raise ConversationNotFoundError(conversation_id)
            messages = [
                StoredMessage.of(m) for m in await repository.messages(conversation_id)
            ]
            runs = [
                AgentRunView.of(r)
                for r in await AgentRunRepository(session).for_conversation(
                    conversation_id
                )
            ]
            visuals = visuals_of(runs)
            pending = await PendingQuizRepository(session).get(conversation_id)
            notices = [
                NoticeView.of(n) for n in await repository.notices(conversation_id)
            ]
            replies = group_replies(
                messages, runs, pending.held_results if pending else None, notices
            )
            if pending is None:
                return ConversationDetail(
                    row.id,
                    row.title,
                    row.created_at,
                    messages,
                    None,
                    runs,
                    visuals,
                    replies,
                )
            # While the Quiz waits, its answer key stays on the server.
            contents = redact_messages(
                [m.content for m in messages], pending.tool_use_id
            )
            messages = [
                replace(m, content=c) for m, c in zip(messages, contents, strict=True)
            ]
            # A Grader run under the pending Quiz opens with a brief that holds
            # the reference answer, so its messages are withheld too.
            runs = [
                replace(r, messages=[])
                if r.parent_tool_use_id == pending.tool_use_id
                else r
                for r in runs
            ]
            view = PendingQuizView(pending.tool_use_id, redact(pending.quiz))
            return ConversationDetail(
                row.id,
                row.title,
                row.created_at,
                messages,
                view,
                runs,
                visuals,
                replies,
            )
