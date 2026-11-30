"""AgentSpec: everything that defines one agent (Specification object)."""

from dataclasses import dataclass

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
