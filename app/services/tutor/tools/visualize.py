"""``visualize``: the Tutor asks a Visualizer for an interactive Visual.

The Visualizer is a Subagent (ADR-0005) whose final tool, ``submit_visual``,
carries the Visual. The Tutor gets back only the title and caption (ADR-0009):
Conversations are replayed append-only, so the HTML would be paid for on every
later turn. The Visual itself, framed by ``frame_document``, is the streamed
Trace payload, and stays stored in the Visualizer's run.
"""

from typing import Any, ClassVar

from pydantic import BaseModel, Field

from app.core.ports import SpanKind
from app.services.agent.calls import current_call
from app.services.agent.events import SubagentEndEvent
from app.services.agent.spec import AgentSpec
from app.services.agent.subagent import SubagentRunner
from app.services.agent.tool import BlockResult, ToolError
from app.services.tutor.visuals import (
    CHECK_VISUAL,
    SUBMIT_VISUAL,
    VISUALIZE,
    CheckVisualInput,
    SubmitVisualInput,
    Visual,
    describe_issues,
)
from app.utils.html_syntax import check_html_syntax

VISUALIZE_FAILED = (
    "The Visualizer could not finish ({status}). Continue without a Visual."
)


class VisualizeInput(BaseModel):
    concept: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"\S",
        description="The Concept's name. Reuse an existing name when it fits.",
    )
    idea: str = Field(
        min_length=1,
        max_length=1000,
        pattern=r"\S",
        description="The one idea the Visual must show.",
    )
    interaction: str = Field(
        min_length=1,
        max_length=500,
        pattern=r"\S",
        description=(
            "What the User should be able to do, e.g. 'drag the right-angle vertex'."
        ),
    )


def visualize_brief(concept: str, idea: str, interaction: str) -> str:
    """The Visualizer's whole context."""
    return f"Concept: {concept}\n\nIdea: {idea}\n\nInteraction: {interaction}"


class CheckVisual:
    """The Visualizer's syntax check for a draft: the same check
    ``submit_visual`` runs, so a draft that passes here submits."""

    name = CHECK_VISUAL
    description = (
        "Check a draft's HTML and every inline script for syntax errors. Returns "
        "'No errors.' or each error's line and column in your HTML and a message."
    )
    input_model: ClassVar[type[BaseModel]] = CheckVisualInput

    async def run(self, tool_input: Any) -> Any:
        """The Visualizer reads the errors as text; the Trace keeps them as
        ``{"errors": [{line, column, message}]}``, empty when there are none."""
        assert isinstance(tool_input, CheckVisualInput)
        issues = check_html_syntax(tool_input.html)
        return BlockResult(
            blocks=[{"type": "text", "text": describe_issues(issues)}],
            trace={
                "errors": [
                    {"line": i.line, "column": i.column, "message": i.message}
                    for i in issues
                ]
            },
        )


class SubmitVisual:
    """The Visualizer's final tool: its input is the Visual. Never runs."""

    name = SUBMIT_VISUAL
    description = (
        "Submit the finished Visual: its title, a caption naming every control, "
        "and its HTML. This ends your work."
    )
    input_model: ClassVar[type[BaseModel]] = SubmitVisualInput

    async def run(self, tool_input: Any) -> Any:
        raise RuntimeError("submit_visual ends the run; it is never run as a tool")


class Visualize:
    name = VISUALIZE
    # Traced as the Visualizer's own agent observation, not a tool span.
    trace_kind: ClassVar[SpanKind | None] = None
    description = (
        "Ask a Visualizer to build an interactive Visual for one idea within a "
        "Concept, shown to the User inline in your reply. It works in a fresh "
        "context that sees only your concept, idea and interaction, and returns "
        "the Visual's title and caption, which names its controls."
    )
    input_model: ClassVar[type[BaseModel]] = VisualizeInput

    def __init__(self, runner: SubagentRunner, spec: AgentSpec) -> None:
        self._runner = runner
        self._spec = spec

    async def run(self, tool_input: Any) -> Any:
        """Raises ``ToolError`` for any run that does not complete (error,
        refusal, cap), so the Tutor gets an ``is_error`` result."""
        assert isinstance(tool_input, VisualizeInput)
        call = current_call.get()
        if call is None or call.runs is None:
            raise RuntimeError("visualize must run inside an agent loop with a store")
        brief = visualize_brief(
            tool_input.concept, tool_input.idea, tool_input.interaction
        )
        status, result = "failed", None
        async for event in self._runner.run(
            self._spec, brief, call.tool_use_id, call.runs
        ):
            if isinstance(event, SubagentEndEvent):
                status, result = event.status, event.result
            call.emit(event)
        if status != "completed" or result is None:
            raise ToolError(VISUALIZE_FAILED.format(status=status))
        visual = Visual.of(call.tool_use_id, SubmitVisualInput.model_validate(result))
        return BlockResult(
            blocks=[
                {
                    "type": "text",
                    "text": f"Visual shown: {visual.title}\n\n{visual.caption}",
                }
            ],
            trace=visual.trace(),
        )
