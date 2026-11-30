"""AgentLoop: one hand-written loop runs every agent (ADR-0001).

Stop reasons:

- ``end_turn``: finish.
- ``tool_use``: run every requested tool concurrently and return all results
  in one user-role message, failures marked ``is_error``.
- ``max_tokens`` and ``refusal``: end with a notice; no tool in that response
  runs (tail repair answers them on the next run).
- ``pause_turn``: a server tool paused the turn; send again with no extra
  message and the reply continues. Each continuation counts as a tool round.

A call to ``spec.pause_tool`` pauses the run: the other calls in that
response run and their results are held, not sent; the sink stores the pause
and the stream ends with a ``PausedEvent``. Only one pause per response: any
further call to the pause tool gets an ``is_error`` result.

A tool in ``spec.once_per_run`` runs at most once per run: its first valid
call runs, and any later one, in the same response or a later round, gets an
``is_error`` result without running.

A valid call to ``spec.final_tool`` ends the run at once: the call is the
result, so nothing runs and no tool results are stored. An invalid one gets
its ``is_error`` result like any other tool, so the model can try again.

Each client tool runs with ``current_call`` set (``app.services.agent.calls``):
events a tool emits, such as a Subagent run it starts, stream as they arrive,
before that round's results.

Reaching the spec's tool-round cap ends the turn with a notice once that
round's results are stored.

Tracing (ADR-0008): each run is an ``agent`` observation, under the span the
caller passes, else the one a running tool set (a Subagent), else as a new
trace. Inside it, each model request is a ``generate-response`` generation and
each client tool call a sibling of the generation that requested it, typed as
the registry says (``ToolRegistry.trace_kind``).
"""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from contextlib import aclosing
from typing import Any, Protocol

from app.core.config import ModelPrice
from app.core.ports import (
    ApiMessage,
    ContentBlock,
    GenerationFacts,
    ModelClient,
    ModelRequest,
    ModelResponse,
    Span,
    Tracer,
)
from app.services.agent.calls import AgentRunStore, ToolCall, current_call
from app.services.agent.events import (
    ErrorEvent,
    NoticeEvent,
    PausedEvent,
    ServerToolEvent,
    SubagentEvent,
    TextDeltaEvent,
    ThinkingSummaryEvent,
    ToolCallEvent,
    ToolResultEvent,
    TurnEndEvent,
    UsageEvent,
)
from app.services.agent.spec import AgentSpec
from app.services.agent.tool import ToolOutcome, error_outcome
from app.services.agent.tracing import NOOP_TRACER, RunObserver, current_span
from app.services.agent.usage import RequestMetadata, cost_usd

logger = logging.getLogger(__name__)

MODEL_FAILED = "The Tutor could not reply. Try again."
ONE_PAUSE = "Only one {name} call is allowed per response. This one was not run."
ONCE_PER_RUN = (
    "Only one {name} call is allowed per reply. This one was not run; "
    "continue without it."
)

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

    async def pause(self, call: ContentBlock, held: list[ContentBlock]) -> None:
        """Store a pause on ``call`` with the held results of the other calls."""
        ...


class AgentLoop:
    def __init__(
        self,
        model_client: ModelClient,
        prices: Mapping[str, ModelPrice],
        tracer: Tracer = NOOP_TRACER,
    ) -> None:
        self._model = model_client
        self._prices = prices
        self._tracer = tracer

    async def run(
        self,
        spec: AgentSpec,
        history: list[ApiMessage],
        sink: MessageSink,
        runs: AgentRunStore | None = None,
        span: Span | None = None,
    ) -> AsyncIterator[SubagentEvent]:
        """Run ``spec`` from ``history``. ``runs`` stores the Subagent runs
        its tools start; ``span`` is the parent of this run's span."""
        attributes: dict[str, Any] = {"model": spec.model, "effort": spec.effort}
        parent = span or current_span.get()
        if parent is None:
            agent = self._tracer.trace(spec.name, kind="agent", input=history[-1:])
        else:
            agent = parent.child(
                spec.name, "agent", input=history[-1:], metadata=attributes
            )
        observer = RunObserver()
        try:
            async with aclosing(self._run(spec, history, sink, runs, agent)) as events:
                async for event in events:
                    observer.observe(event)
                    yield event
        except BaseException as exc:
            observer.interrupted(exc)
            raise
        finally:
            agent.end(
                output=observer.reply,
                error=observer.error,
                metadata=observer.metadata,
            )

    async def _run(
        self,
        spec: AgentSpec,
        history: list[ApiMessage],
        sink: MessageSink,
        runs: AgentRunStore | None,
        agent: Span,
    ) -> AsyncGenerator[SubagentEvent]:
        messages = list(history)
        rounds = 0
        ran_once: set[str] = set()  # names from spec.once_per_run already run
        while True:
            response: ModelResponse | None = None
            async for event in self._request(spec, messages, sink, agent):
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
                # Each continuation counts toward the tool-round cap, so a model
                # that keeps pausing cannot spend tokens without limit. A capped
                # pause stays the tail, which Retry resumes.
                rounds += 1
                if rounds >= spec.max_tool_rounds:
                    yield NoticeEvent("tool_round_cap", NOTICES["tool_round_cap"])
                    yield TurnEndEvent(stop)
                    return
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
            if _final_call(spec, calls) is not None:
                yield TurnEndEvent(stop)
                return
            pause = _pause_call(spec, calls)
            repeats = _repeat_calls(spec, calls, ran_once)
            emitted: asyncio.Queue[SubagentEvent] = asyncio.Queue()
            gathered = asyncio.gather(
                *(
                    self._outcome(spec, call, pause, repeats, emitted, runs, agent)
                    for call in calls
                    if call is not pause
                )
            )
            try:
                async for event in _drain(emitted, gathered):
                    yield event
            finally:
                gathered.cancel()  # no-op once done; Stop cancels running tools
            outcomes = gathered.result()
            results = [outcome.block for outcome in outcomes]
            if pause is not None:
                ran = [call for call in calls if call is not pause]
                await sink.pause(pause, results)
                for call, outcome in zip(ran, outcomes, strict=True):
                    yield ToolResultEvent(call["id"], outcome.content, outcome.is_error)
                yield PausedEvent(pause["id"], pause.get("input"))
                return
            await sink.tool_results(results)
            messages.append({"role": "user", "content": results})
            for call, outcome in zip(calls, outcomes, strict=True):
                yield ToolResultEvent(call["id"], outcome.content, outcome.is_error)

            rounds += 1
            if rounds >= spec.max_tool_rounds:
                yield NoticeEvent("tool_round_cap", NOTICES["tool_round_cap"])
                yield TurnEndEvent(stop)
                return

    async def _outcome(
        self,
        spec: AgentSpec,
        call: ContentBlock,
        pause: ContentBlock | None,
        repeats: set[str],
        emitted: asyncio.Queue[SubagentEvent],
        runs: AgentRunStore | None,
        agent: Span,
    ) -> ToolOutcome:
        # Each gathered call runs in its own task, so these settings are its own.
        current_call.set(ToolCall(call["id"], emitted.put_nowait, runs))
        kind = spec.tools.trace_kind(call["name"])
        tool = (
            None
            if kind is None
            else agent.child(
                call["name"],
                kind,
                input=call.get("input"),
                metadata={"tool_use_id": call["id"]},
            )
        )
        # A Subagent this call starts nests under its span, or, for a tool
        # traced as no span of its own, directly under this agent.
        current_span.set(tool or agent)
        outcome: ToolOutcome | None = None
        try:
            if call["id"] in repeats:
                outcome = error_outcome(
                    call["id"], ONCE_PER_RUN.format(name=call["name"])
                )
            elif pause is not None and call["name"] == spec.pause_tool:
                outcome = spec.tools.validate(call) or error_outcome(
                    call["id"], ONE_PAUSE.format(name=spec.pause_tool)
                )
            else:
                outcome = await spec.tools.execute(call)
            return outcome
        finally:
            if tool is None:
                pass
            elif outcome is None:  # cancelled by Stop or a disconnect
                tool.end(error="cancelled")
            elif outcome.is_error:
                tool.end(error=str(outcome.content))
            else:
                tool.end(output=outcome.content)

    async def _request(
        self,
        spec: AgentSpec,
        messages: list[ApiMessage],
        sink: MessageSink,
        agent: Span,
    ) -> AsyncIterator[TextDeltaEvent | ErrorEvent | UsageEvent | ModelResponse]:
        """Stream one response, store it, and yield it last."""
        request = ModelRequest(
            model=spec.model,
            effort=spec.effort,
            system=spec.system,
            messages=list(messages),
            max_tokens=spec.max_tokens,
            tools=[*spec.tools.definitions(), *spec.server_tools],
            tool_choice=spec.tool_choice,
        )
        # Role-labelled and faithful to what the model saw, system prompt
        # first, so Langfuse renders it as a conversation.
        generation = agent.child(
            "generate-response",
            "generation",
            input=[{"role": "system", "content": request.system}, *request.messages],
            metadata={"effort": spec.effort, "max_tokens": spec.max_tokens},
            model=spec.model,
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
        except Exception as exc:
            logger.exception("Model request failed for agent %s", spec.name)
            generation.end(error=f"{type(exc).__name__}: {exc}")
            yield ErrorEvent(MODEL_FAILED)
            return
        except BaseException:
            generation.end(error="cancelled")
            raise
        if response is None:
            logger.error("Model stream ended without a response")
            generation.end(error="The stream ended without a response")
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
        generation.end(
            output=response.content,
            generation=GenerationFacts(
                model=metadata.model,
                usage=metadata.usage,
                cost_usd=metadata.cost_usd,
                time_to_first_token_ms=metadata.time_to_first_token_ms,
                stop_reason=metadata.stop_reason,
            ),
        )
        await sink.assistant(response.content, metadata)
        yield UsageEvent(
            metadata.model,
            metadata.usage,
            metadata.time_to_first_token_ms,
            metadata.total_ms,
            metadata.cost_usd,
        )
        yield response


async def _drain[T](
    queue: asyncio.Queue[T], work: asyncio.Future[Any]
) -> AsyncIterator[T]:
    """Yield what ``queue`` receives until ``work`` is done, then the rest."""
    while not work.done():
        getter = asyncio.ensure_future(queue.get())
        await asyncio.wait({getter, work}, return_when=asyncio.FIRST_COMPLETED)
        if getter.done():
            yield getter.result()
        else:
            getter.cancel()
    while not queue.empty():
        yield queue.get_nowait()


def _final_call(spec: AgentSpec, calls: list[ContentBlock]) -> ContentBlock | None:
    """The first valid call to the spec's final tool, if any."""
    if spec.final_tool is None:
        return None
    return next(
        (
            call
            for call in calls
            if call["name"] == spec.final_tool and spec.tools.validate(call) is None
        ),
        None,
    )


def _pause_call(spec: AgentSpec, calls: list[ContentBlock]) -> ContentBlock | None:
    """The first call to the pause tool whose input is valid, if any. An
    invalid one runs through the registry and gets its ``is_error`` result."""
    if spec.pause_tool is None:
        return None
    return next(
        (
            call
            for call in calls
            if call["name"] == spec.pause_tool and spec.tools.validate(call) is None
        ),
        None,
    )


def _repeat_calls(
    spec: AgentSpec, calls: list[ContentBlock], ran_once: set[str]
) -> set[str]:
    """Ids of the calls to a ``spec.once_per_run`` tool that must not run:
    every valid call after the first in the run. Adds the names that run now
    to ``ran_once``. An invalid call claims nothing: it gets its own
    ``is_error`` result from the registry."""
    repeats: set[str] = set()
    for call in calls:
        name = call["name"]
        if name not in spec.once_per_run or spec.tools.validate(call) is not None:
            continue
        if name in ran_once:
            repeats.add(call["id"])
        else:
            ran_once.add(name)
    return repeats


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
