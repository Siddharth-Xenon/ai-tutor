"""Scripted fake ``ModelClient``: streams pre-set responses in order."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from app.core.ports import ModelRequest, ModelResponse, ModelStreamEvent, TextDelta

DEFAULT_USAGE: dict[str, int] = {
    "input_tokens": 1200,
    "output_tokens": 300,
    "cache_read_input_tokens": 1000,
    "cache_creation_input_tokens": 0,
}


@dataclass(slots=True)
class ScriptedReply:
    """One scripted response: its text, streamed in ``chunks`` pieces."""

    text: str
    stop_reason: str = "end_turn"
    usage: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_USAGE))
    chunks: int = 3
    error: Exception | None = None


class ScriptedModelClient:
    """Replies with the scripted responses in order and records each request."""

    def __init__(self, replies: list[ScriptedReply] | None = None) -> None:
        self._replies = list(replies or [])
        self.requests: list[ModelRequest] = []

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
        yield ModelResponse(
            model=request.model,
            content=[
                {"type": "thinking", "thinking": "Plan the reply.", "signature": "x"},
                {"type": "text", "text": reply.text},
            ],
            stop_reason=reply.stop_reason,
            usage=dict(reply.usage),
        )
