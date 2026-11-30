"""The Tutor's prompt and AgentSpec."""

from functools import cache
from pathlib import Path

from app.core.config import Settings
from app.services.agent.spec import AgentSpec
from app.services.agent.tool import ToolRegistry
from app.services.tutor.quiz import ASK_QUIZ

_PROMPTS = Path(__file__).resolve().parents[2] / "prompts"


@cache
def load_prompt(name: str) -> str:
    """Read ``app/prompts/<name>.md`` once. The text must stay byte-stable so
    the cached system prompt keeps hitting."""
    return (_PROMPTS / f"{name}.md").read_text(encoding="utf-8")


WEB_SEARCH: dict[str, str] = {"type": "web_search_20260209", "name": "web_search"}
"""Server tool: the API runs it. Results stay in the Conversation; never indexed."""


def tutor_spec(settings: Settings, tools: ToolRegistry) -> AgentSpec:
    return AgentSpec(
        name="tutor",
        system=load_prompt("tutor"),
        model=settings.tutor_model,
        effort=settings.tutor_effort,
        max_tokens=settings.tutor_max_tokens,
        max_tool_rounds=settings.tutor_max_tool_rounds,
        tools=tools,
        server_tools=(WEB_SEARCH,),
        pause_tool=ASK_QUIZ,
    )
