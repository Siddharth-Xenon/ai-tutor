"""The Tutor's prompt and AgentSpec."""

from app.core.config import Settings
from app.services.agent.spec import AgentSpec
from app.services.agent.tool import ToolRegistry
from app.services.tutor.quiz import ASK_QUIZ
from app.services.tutor.visuals import SUBMIT_VISUAL, VISUALIZE, VISUALIZER
from app.utils.prompts import load_prompt

__all__ = ["load_prompt", "researcher_spec", "tutor_spec", "visualizer_spec"]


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
        # One Visual per reply keeps replies focused and bounds their cost.
        once_per_run=frozenset({VISUALIZE}),
    )


def researcher_spec(settings: Settings, tools: ToolRegistry) -> AgentSpec:
    """One level deep: ``tools`` holds ``search_sources`` and nothing that
    delegates, pauses or records Mastery."""
    return AgentSpec(
        name="researcher",
        system=load_prompt("researcher"),
        model=settings.researcher_model,
        effort=settings.researcher_effort,
        max_tokens=settings.researcher_max_tokens,
        max_tool_rounds=settings.subagent_max_tool_rounds,
        tools=tools,
        server_tools=(WEB_SEARCH,),
    )


def visualizer_spec(settings: Settings, tools: ToolRegistry) -> AgentSpec:
    """One level deep: ``tools`` ends with ``submit_visual``, whose valid call
    ends the run. No server tools: the Visualizer never searches. The final
    tool is not forced, so the Visualizer may call its other tools first."""
    return AgentSpec(
        name=VISUALIZER,
        system=load_prompt("visualizer"),
        model=settings.visualizer_model,
        effort=settings.visualizer_effort,
        max_tokens=settings.visualizer_max_tokens,
        max_tool_rounds=settings.subagent_max_tool_rounds,
        tools=tools,
        final_tool=SUBMIT_VISUAL,
    )
