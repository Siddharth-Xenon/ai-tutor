"""Subagent runs: a fresh ``AgentLoop`` from an ``AgentSpec`` (ADR-0005).

A Subagent starts with an empty context holding only its brief, is exactly one
level deep (its spec has no pause tool; the caller gives it no delegation
tools) and has its own tool-round cap. Its transcript is stored as an agent
run through an ``AgentRunStore``, and every event it streams carries its
``run_id``, between a ``subagent_start`` and a ``subagent_end``.

Statuses: ``completed``, ``failed`` (model error, ``max_tokens``, or no valid
final-tool call when the spec has one), ``refused``, ``capped`` and
``cancelled`` (Stop or a disconnect; stored, never streamed).
"""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from typing import Any

from app.core.ports import ContentBlock, Span
from app.services.agent.calls import AgentRunStore
from app.services.agent.events import (
    ErrorEvent,
    NoticeEvent,
    SubagentEndEvent,
    SubagentEvent,
    SubagentStartEvent,
    ToolCallEvent,
)
from app.services.agent.loop import AgentLoop
from app.services.agent.spec import AgentSpec
from app.services.agent.usage import RequestMetadata

__all__ = ["AgentRunStore", "SubagentRunner", "merge"]

_CLEANUP: set[asyncio.Future[None]] = set()
"""Writes that record a cancelled run; held so they finish after Stop."""

_NOTICE_STATUS = {
    "refusal": "refused",
    "tool_round_cap": "capped",
    "max_tokens": "failed",
}


class _RunSink:
    """The loop's ``MessageSink`` for one agent run."""

    def __init__(self, store: AgentRunStore, run_id: str) -> None:
        self._store = store
        self._run_id = run_id

    async def assistant(
        self, content: list[ContentBlock], metadata: RequestMetadata
    ) -> None:
        await self._store.add_message(self._run_id, "assistant", content, metadata)

    async def tool_results(self, content: list[ContentBlock]) -> None:
        await self._store.add_message(self._run_id, "user", content, None)

    async def pause(self, call: ContentBlock, held: list[ContentBlock]) -> None:
        raise RuntimeError("A Subagent cannot pause")


class SubagentRunner:
    def __init__(self, loop: AgentLoop) -> None:
        self._loop = loop

    async def run(
        self,
        spec: AgentSpec,
        brief: str,
        parent_tool_use_id: str,
        store: AgentRunStore,
        span: Span | None = None,
    ) -> AsyncIterator[SubagentEvent]:
        """Run ``spec`` on ``brief`` alone and stream its tagged events.

        Raises ``ValueError`` for a spec that could pause (Subagents are one
        level deep). On cancellation or an early close the run is stored as
        ``cancelled``; on any other exception, as ``failed``.
        ``span`` is the trace parent; by default the calling tool's span.
        """
        if spec.pause_tool is not None:
            raise ValueError("A Subagent spec must not have a pause tool")
        run_id = str(uuid.uuid7())
        await store.start(run_id, parent_tool_use_id, spec.name, spec.model)
        history: list[dict[str, Any]] = [
            {"role": "user", "content": [{"type": "text", "text": brief}]}
        ]
        status = "completed"
        result: Any = None
        try:
            await store.add_message(run_id, "user", history[0]["content"], None)
            yield SubagentStartEvent(run_id, spec.name, parent_tool_use_id)
            async for event in self._loop.run(
                spec, history, _RunSink(store, run_id), span=span
            ):
                if isinstance(event, ErrorEvent):
                    status = "failed"
                elif isinstance(event, NoticeEvent):
                    status = _NOTICE_STATUS.get(event.kind, "failed")
                elif isinstance(event, ToolCallEvent) and _is_final(spec, event):
                    result = event.input
                yield replace(event, run_id=run_id)
        except asyncio.CancelledError, GeneratorExit:
            # Stop, a disconnect, or the caller closing the stream early: the
            # server keeps cancelling, so the write that records it must be
            # shielded or it never lands.
            finish = asyncio.ensure_future(store.finish(run_id, "cancelled"))
            _CLEANUP.add(finish)
            finish.add_done_callback(_CLEANUP.discard)
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(finish)
            raise
        except Exception:
            # Any other failure (a store write, a bug in a tool or the loop)
            # still ends the run. If recording that fails too, the original
            # error is the one worth raising.
            with contextlib.suppress(Exception):
                await store.finish(run_id, "failed")
            raise
        if status == "completed" and spec.final_tool is not None and result is None:
            status = "failed"  # ended without a valid verdict
        await store.finish(run_id, status)
        yield SubagentEndEvent(
            run_id, status, result if status == "completed" else None
        )


def _is_final(spec: AgentSpec, event: ToolCallEvent) -> bool:
    if event.tool != spec.final_tool:
        return False
    block = {"id": event.id, "name": event.tool, "input": event.input}
    return spec.tools.validate(block) is None


async def merge[T](streams: Sequence[AsyncIterator[T]]) -> AsyncIterator[T]:
    """Interleave several streams as their items arrive (concurrent runs).

    The first failure is raised once every stream has ended. On cancellation
    every stream is cancelled and awaited, so each can store its own state.
    """
    queue: asyncio.Queue[tuple[bool, Any]] = asyncio.Queue()

    async def pump(stream: AsyncIterator[T]) -> None:
        try:
            async for item in stream:
                queue.put_nowait((False, item))
        finally:
            queue.put_nowait((True, None))

    tasks = [asyncio.create_task(pump(s)) for s in streams]
    try:
        finished = 0
        while finished < len(tasks):
            done, item = await queue.get()
            if done:
                finished += 1
            else:
                yield item
        for task in tasks:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
