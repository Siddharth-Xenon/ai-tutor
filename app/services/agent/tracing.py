"""Tracing inside the agent runtime (ADR-0008): the no-op tracer, the span a
running tool sees, and what an agent run's span records when it ends.

Spans travel as explicit handles. The one ambient value is ``current_span``,
set by ``AgentLoop`` inside each tool's own task (never inside a generator),
so a Subagent a tool starts nests under that tool's span.
"""

import asyncio
from contextvars import ContextVar
from typing import Any

from app.core.ports import GenerationFacts, Span, SpanKind, Tracer
from app.services.agent.events import (
    ErrorEvent,
    NoticeEvent,
    PausedEvent,
    SubagentEvent,
    TextDeltaEvent,
    TurnEndEvent,
    UsageEvent,
)


class NoopSpan:
    def child(
        self,
        name: str,
        kind: SpanKind,
        *,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Span:
        return self

    def end(
        self,
        *,
        output: Any = None,
        error: str | None = None,
        generation: GenerationFacts | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return None


class NoopTracer:
    """Tracing off: no keys, demo mode and tests that do not look."""

    def trace(
        self,
        name: str,
        *,
        kind: SpanKind = "span",
        session_id: str | None = None,
        input: Any = None,
    ) -> Span:
        return NOOP_SPAN

    def shutdown(self) -> None:
        return None


NOOP_SPAN: Span = NoopSpan()
NOOP_TRACER: Tracer = NoopTracer()

current_span: ContextVar[Span | None] = ContextVar("current_span", default=None)
"""The span of the tool call running in this task, if any."""


class RunObserver:
    """Watches a run's own events (``run_id`` is ``None``; a nested Subagent's
    are tagged) and summarizes it for its span: the reply as output (best
    practice: what a reviewer reads at a glance), how it ended as metadata."""

    def __init__(self) -> None:
        self._streaming: list[str] = []
        self._replies: list[str] = []
        self._ended: str | None = None
        self.error: str | None = None

    def observe(self, event: SubagentEvent | Any) -> None:
        if getattr(event, "run_id", None) is not None:
            return
        match event:
            case TextDeltaEvent(text=text):
                self._streaming.append(text)
            case UsageEvent():
                # One request finished. A turn's reply is the text of all its
                # requests: text before a tool call is part of what the User
                # reads.
                text = "".join(self._streaming).strip()
                if text:
                    self._replies.append(text)
                self._streaming.clear()
            case TurnEndEvent(stop_reason=stop):
                self._ended = stop
            case PausedEvent():
                self._ended = "paused"
            case NoticeEvent(kind=kind):
                self._ended = kind
            case ErrorEvent(message=message):
                self.error = message
            case _:
                pass

    @property
    def reply(self) -> str:
        return "\n\n".join(self._replies)

    @property
    def metadata(self) -> dict[str, Any]:
        return {"ended": self._ended}

    def interrupted(self, exc: BaseException) -> None:
        """Record why the run stopped early: Stop or a disconnect cancels."""
        if isinstance(exc, asyncio.CancelledError | GeneratorExit):
            self.error = "cancelled"
        else:
            self.error = f"{type(exc).__name__}: {exc}"
