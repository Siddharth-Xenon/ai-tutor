"""AgentLoop: one hand-written loop runs every agent (ADR-0001).

Stop reasons:

- ``end_turn``: finish.
- ``tool_use``: run every requested tool concurrently and return all results
  in one user-role message, failures marked ``is_error``.
- ``max_tokens`` and ``refusal``: end with a notice; no tool in that response
  runs (tail repair answers them on the next run).
- ``pause_turn``: a server tool paused the turn; send again with no extra
  message and the reply continues.

Reaching the spec's tool-round cap ends the turn with a notice once that
round's results are stored.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Mapping
from typing import Protocol

from app.core.config import ModelPrice
from app.core.ports import (
    ApiMessage,
    ContentBlock,
    ModelClient,
    ModelRequest,
    ModelResponse,
)
from app.services.agent.events import (
    ErrorEvent,
    NoticeEvent,
    RunEvent,
    ServerToolEvent,
    TextDeltaEvent,
    ThinkingSummaryEvent,
    ToolCallEvent,
    ToolResultEvent,
    TurnEndEvent,
)
from app.services.agent.spec import AgentSpec
from app.services.agent.usage import RequestMetadata, cost_usd

logger = logging.getLogger(__name__)

MODEL_FAILED = "The Tutor could not reply. Try again."

NOTICES: dict[str, str] = {
    "max_tokens": "The reply was cut off because it reached the length limit.",
    "refusal": "The model declined to continue this reply.",
    "tool_round_cap": "The reply stopped after reaching the tool step limit.",
}


class MessageSink(Protocol):
    """Stores each message as soon as it is complete."""

    async def assistant(
        self, content: list[ContentBlock], metadata: RequestMetadata
    ) -> None: ...

    async def tool_results(self, content: list[ContentBlock]) -> None: ...


class AgentLoop:
    def __init__(
        self, model_client: ModelClient, prices: Mapping[str, ModelPrice]
    ) -> None:
        self._model = model_client
        self._prices = prices

    async def run(
        self, spec: AgentSpec, history: list[ApiMessage], sink: MessageSink
    ) -> AsyncIterator[RunEvent]:
        messages = list(history)
        rounds = 0
        while True:
            response: ModelResponse | None = None
            async for event in self._request(spec, messages, sink):
                if isinstance(event, ModelResponse):
                    response = event
                else:
                    yield event
            if response is None:
                return  # the failure was already reported
            messages.append({"role": "assistant", "content": response.content})

            for block in response.content:
                if block["type"] == "thinking" and block.get("thinking"):
                    yield ThinkingSummaryEvent(block["thinking"])
            for server_event in _server_tool_events(response.content):
                yield server_event

            stop = response.stop_reason
            if stop == "pause_turn":
                continue  # the paused response is the last message; resend it
            if stop in ("max_tokens", "refusal"):
                yield NoticeEvent(stop, NOTICES[stop])
                yield TurnEndEvent(stop)
                return
            calls = [b for b in response.content if b["type"] == "tool_use"]
            if stop != "tool_use" or not calls:
                yield TurnEndEvent(stop)
                return

            for call in calls:
                yield ToolCallEvent(call["id"], call["name"], call.get("input"))
            outcomes = await asyncio.gather(
                *(spec.tools.execute(call) for call in calls)
            )
            results = [outcome.block for outcome in outcomes]
            await sink.tool_results(results)
            messages.append({"role": "user", "content": results})
            for call, outcome in zip(calls, outcomes, strict=True):
                yield ToolResultEvent(call["id"], outcome.content, outcome.is_error)

            rounds += 1
            if rounds >= spec.max_tool_rounds:
                yield NoticeEvent("tool_round_cap", NOTICES["tool_round_cap"])
                yield TurnEndEvent(stop)
                return

    async def _request(
        self, spec: AgentSpec, messages: list[ApiMessage], sink: MessageSink
    ) -> AsyncIterator[TextDeltaEvent | ErrorEvent | ModelResponse]:
        """Stream one response, store it, and yield it last."""
        request = ModelRequest(
            model=spec.model,
            effort=spec.effort,
            system=spec.system,
            messages=list(messages),
            max_tokens=spec.max_tokens,
            tools=[*spec.tools.definitions(), *spec.server_tools],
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
            logger.exception("Model request failed for agent %s", spec.name)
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
            cost_usd=cost_usd(response.usage, self._prices.get(response.model)),
        )
        await sink.assistant(response.content, metadata)
        yield response


def _server_tool_events(content: list[ContentBlock]) -> list[ServerToolEvent]:
    """Pair each ``server_tool_use`` with its result block, for the Trace."""
    results: dict[str, object] = {
        b["tool_use_id"]: b.get("content")
        for b in content
        if b["type"].endswith("_tool_result") and "tool_use_id" in b
    }
    return [
        ServerToolEvent(
            b["id"], b["name"], b.get("input"), _summarize(results.get(b["id"]))
        )
        for b in content
        if b["type"] == "server_tool_use"
    ]


def _summarize(content: object) -> object:
    """Search hits as ``{url, title}``; an error result as its code."""
    if isinstance(content, list):
        hits: list[ContentBlock] = [h for h in content if isinstance(h, dict)]  # pyright: ignore[reportUnknownVariableType]
        return [{"url": h.get("url"), "title": h.get("title")} for h in hits]
    if isinstance(content, dict):
        error: ContentBlock = content  # pyright: ignore[reportUnknownVariableType]
        return error.get("error_code")
    return content


def _ms(start: float, end: float) -> int:
    return round((end - start) * 1000)
