"""AgentSpec: everything that defines one agent (Specification object)."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.core.ports import ContentBlock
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

    def first_valid_call(
        self, calls: Iterable[ContentBlock], tool: str | None
    ) -> ContentBlock | None:
        """The first call to ``tool`` whose input is valid, if any; always
        ``None`` when ``tool`` is (the spec has no such tool). An invalid call
        runs through the registry and gets its ``is_error`` result."""
        if tool is None:
            return None
        return next(
            (
                call
                for call in calls
                if call["name"] == tool and self.tools.validate(call) is None
            ),
            None,
        )
