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
