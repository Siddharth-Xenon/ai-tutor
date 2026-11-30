"""Scripted fake ``ModelClient``: streams pre-set responses in order."""

import asyncio
import threading
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.core.ports import (
    ContentBlock,
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    TextDelta,
)

DEFAULT_USAGE: dict[str, int] = {
    "input_tokens": 1200,
    "output_tokens": 300,
    "cache_read_input_tokens": 1000,
    "cache_creation_input_tokens": 0,
}


@dataclass(slots=True)
class ToolCall:
    """One scripted ``tool_use`` block."""

    name: str
    input: dict[str, Any]
    id: str = ""


@dataclass(slots=True)
class ScriptedReply:
    """One scripted response: its text, streamed in ``chunks`` pieces, then any
    tool calls. ``stop_reason`` defaults to ``tool_use`` when there are calls."""

    text: str
    stop_reason: str | None = None
    usage: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_USAGE))
    chunks: int = 3
    error: Exception | None = None
    tool_calls: list[ToolCall] = field(default_factory=list[ToolCall])
    thinking: str = "Plan the reply."
    hold: asyncio.Event | None = None
    """When set: stream the first chunk, set this event, then never finish."""
    release: threading.Event | None = None
    """When set: stream the text, then wait for another thread (a browser
    test) to set this before finishing the response."""
    blocks: list[ContentBlock] = field(default_factory=list[ContentBlock])
    """Raw blocks after the text, e.g. ``server_tool_use`` and its result."""


class ScriptedModelClient:
    """Replies with the scripted responses in order and records each request."""

    def __init__(self, replies: list[ScriptedReply] | None = None) -> None:
        self._replies = list(replies or [])
        self.requests: list[ModelRequest] = []
        self._ids = 0

    def script(self, *replies: ScriptedReply) -> None:
        self._replies.extend(replies)

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        self.requests.append(request)
        if not self._replies:
            raise AssertionError("ScriptedModelClient has no reply left")
        reply = self._replies.pop(0)
        if reply.error is not None:
            raise reply.error
        step = max(1, -(-len(reply.text) // reply.chunks))
        for start in range(0, len(reply.text), step):
            yield TextDelta(reply.text[start : start + step])
            if reply.hold is not None:
                reply.hold.set()
                await asyncio.Event().wait()
        if reply.release is not None:
            # Set from another thread, so an asyncio.Event can't carry it.
            while not reply.release.is_set():  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        content: list[ContentBlock] = [
            {"type": "thinking", "thinking": reply.thinking, "signature": "x"},
        ]
        if reply.text:
            content.append({"type": "text", "text": reply.text})
        content.extend(reply.blocks)
        for call in reply.tool_calls:
            self._ids += 1
            content.append(
                {
                    "type": "tool_use",
                    "id": call.id or f"toolu_{self._ids:02d}",
                    "name": call.name,
                    "input": call.input,
                }
            )
        stop = reply.stop_reason or ("tool_use" if reply.tool_calls else "end_turn")
        yield ModelResponse(
            model=request.model,
            content=content,
            stop_reason=stop,
            usage=dict(reply.usage),
        )
