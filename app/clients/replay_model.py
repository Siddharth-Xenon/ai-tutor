"""``ModelClient`` for demo mode: streams recorded responses, calls no model.

The recording is loaded on first use (it is read from the database) and each
response's text is streamed in small pieces, so playback looks live.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

from app.core.ports import ModelRequest, ModelResponse, ModelStreamEvent, TextDelta
from app.services.agent.recording import Recording

CHUNK_CHARS = 12


class ReplayModelClient:
    def __init__(
        self, load: Callable[[], Awaitable[Recording]], *, delay_s: float = 0.02
    ) -> None:
        self._load = load
        self._recording: Recording | None = None
        self._delay_s = delay_s

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        if self._recording is None:
            self._recording = await self._load()
        response = self._recording.next_response(request)
        for block in response.content:
            if block.get("type") != "text":
                continue
            text: str = block.get("text", "")
            for start in range(0, len(text), CHUNK_CHARS):
                if self._delay_s:
                    await asyncio.sleep(self._delay_s)
                yield TextDelta(text[start : start + CHUNK_CHARS])
        yield ModelResponse(
            model=response.model,
            content=list(response.content),
            stop_reason=response.stop_reason,
            usage=dict(response.usage),
        )
