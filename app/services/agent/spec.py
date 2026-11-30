"""AgentSpec: everything that defines one agent (Specification object)."""

from dataclasses import dataclass
from typing import Any

from app.services.agent.tool import ToolRegistry


@dataclass(frozen=True, slots=True)
class AgentSpec:
    name: str
    system: str
    model: str
    effort: str
    max_tokens: int
    max_tool_rounds: int
    tools: ToolRegistry
    server_tools: tuple[dict[str, Any], ...] = ()
    """Server tool definitions (run by the API), sent after the client tools."""
    pause_tool: str | None = None
    """A client tool that pauses the run instead of running (the Tutor's
    ``ask_quiz``). At most one per response; the sink stores the pause."""
    tool_choice: dict[str, Any] | None = None
    """Sent with every request when set (e.g. forcing ``final_tool``)."""
    final_tool: str | None = None
    """A client tool whose valid call ends the run: its input is the run's
    result (the Grader's ``submit_grade``). It is never run."""
    once_per_run: frozenset[str] = frozenset()
    """Client tools that run at most once per run (the Tutor's ``visualize``,
    once per reply). The first valid call runs; later ones, in the same
    response or a later round, get an ``is_error`` result and do not run."""
