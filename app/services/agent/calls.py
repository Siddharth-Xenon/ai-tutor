"""What a running tool can see of the call that started it.

The loop sets ``current_call`` around each client tool it runs, so a tool that
starts a Subagent (the Tutor's ``research``) can link the run to its
``tool_use_id``, store it, and stream its events into the parent's stream.
"""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol

from app.core.ports import ContentBlock
from app.services.agent.events import RunStatus, SubagentEvent
from app.services.agent.usage import RequestMetadata


class AgentRunStore(Protocol):
    """Stores agent runs. Each call is its own Unit of Work."""

    async def start(
        self, run_id: str, parent_tool_use_id: str, agent: str, model: str
    ) -> None: ...

    async def add_message(
        self,
        run_id: str,
        role: str,
        content: list[ContentBlock],
        metadata: RequestMetadata | None,
    ) -> None: ...

    async def finish(self, run_id: str, status: RunStatus) -> None: ...


@dataclass(frozen=True, slots=True)
class ToolCall:
    tool_use_id: str
    emit: Callable[[SubagentEvent], None]
    """Streams an event into the parent run, in arrival order."""
    runs: AgentRunStore | None
    """Where Subagent runs started by this call are stored; ``None`` when the
    caller stores none."""


current_call: ContextVar[ToolCall | None] = ContextVar("current_call", default=None)
