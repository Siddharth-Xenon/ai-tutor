"""Run events, each tagged with a ``run_id`` (``None`` for the Tutor)."""

from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class TextDeltaEvent:
    text: str
    run_id: str | None = None
    name: str = "text_delta"


@dataclass(frozen=True, slots=True)
class ThinkingSummaryEvent:
    """The summarized thinking of one response, sent once it is complete."""

    text: str
    run_id: str | None = None
    name: str = "thinking_summary"


@dataclass(frozen=True, slots=True)
class ToolCallEvent:
    id: str
    tool: str
    input: Any
    run_id: str | None = None
    name: str = "tool_call"


@dataclass(frozen=True, slots=True)
class ToolResultEvent:
    """``content`` is the tool's output, or a message safe to show on error."""

    tool_use_id: str
    content: Any
    is_error: bool
    run_id: str | None = None
    name: str = "tool_result"


@dataclass(frozen=True, slots=True)
class ServerToolEvent:
    """A server tool the API ran (e.g. ``web_search``): its input and results.

    ``results`` is a list of ``{url, title}`` for a search, or the error code.
    """

    id: str
    tool: str
    input: Any
    results: Any
    run_id: str | None = None
    name: str = "server_tool"


type NoticeKind = Literal["max_tokens", "refusal", "tool_round_cap", "stopped"]
"""Why a reply ended early. The loop streams the first three; ``stopped``
(Stop or a disconnect) is recorded by the Tutor's turn, never streamed."""


@dataclass(frozen=True, slots=True)
class NoticeEvent:
    """Why a turn ended early: ``max_tokens``, ``refusal`` or ``tool_round_cap``."""

    kind: NoticeKind
    message: str
    run_id: str | None = None
    name: str = "notice"


@dataclass(frozen=True, slots=True)
class UsageEvent:
    """What one model request used, sent once its response is stored.

    ``cost_usd`` is ``None`` when the model has no price in config.
    """

    model: str
    usage: dict[str, int]
    time_to_first_token_ms: int
    total_ms: int
    cost_usd: float | None
    run_id: str | None = None
    name: str = "usage"


@dataclass(frozen=True, slots=True)
class TurnEndEvent:
    stop_reason: str | None
    run_id: str | None = None
    name: str = "turn_end"


@dataclass(frozen=True, slots=True)
class ErrorEvent:
    """A failure the User sees. ``message`` is safe to show: never raw internals."""

    message: str
    run_id: str | None = None
    name: str = "error"


@dataclass(frozen=True, slots=True)
class PausedEvent:
    """The run paused on ``spec.pause_tool``; the stream ends after this.

    ``input`` is the call's full input: callers redact it before it leaves.
    """

    tool_use_id: str
    input: Any
    run_id: str | None = None
    name: str = "paused"


@dataclass(frozen=True, slots=True)
class SubagentStartEvent:
    """A Subagent run started under the call ``parent_tool_use_id``."""

    run_id: str
    agent: str
    parent_tool_use_id: str
    name: str = "subagent_start"


type RunStatus = Literal["completed", "failed", "refused", "capped", "cancelled"]
"""How an agent run ended. ``cancelled`` (Stop or a disconnect) is stored,
never streamed."""


@dataclass(frozen=True, slots=True)
class SubagentEndEvent:
    """A Subagent run ended. ``result`` is the final tool's input (or
    ``None``); it stays on the server."""

    run_id: str
    status: RunStatus
    result: Any = None
    name: str = "subagent_end"


type RunEvent = (
    TextDeltaEvent
    | ThinkingSummaryEvent
    | ToolCallEvent
    | ToolResultEvent
    | ServerToolEvent
    | NoticeEvent
    | UsageEvent
    | TurnEndEvent
    | ErrorEvent
    | PausedEvent
)

type SubagentEvent = RunEvent | SubagentStartEvent | SubagentEndEvent
"""What a Subagent run streams: its start, its tagged loop events, its end."""
