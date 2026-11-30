"""``research``: the Tutor delegates a multi-search question to a Researcher.

The Researcher is a Subagent (ADR-0005) with ``search_sources`` and
``web_search``. Its final answer comes back as a plain-text brief followed by
the ``search_result`` blocks it cited. The brief's citation data is stripped:
the API rejects cited text sent in a user-role message. The cited passages
travel as ``search_result`` blocks instead, so the Tutor can cite them
natively. Web pages it cited become ``search_result`` blocks too, holding the
quoted text.
"""

from typing import Any, ClassVar

from pydantic import BaseModel, Field

from app.core.ports import ContentBlock, SpanKind
from app.services.agent.calls import AgentRunStore, current_call
from app.services.agent.events import SubagentEndEvent
from app.services.agent.spec import AgentSpec
from app.services.agent.subagent import SubagentRunner
from app.services.agent.tool import BlockResult, ToolError
from app.services.agent.usage import RequestMetadata

RESEARCH_FAILED = (
    "The Researcher could not finish ({status}). Answer from what you have, "
    "or search yourself."
)


class ResearchInput(BaseModel):
    question: str = Field(
        min_length=1,
        max_length=2000,
        pattern=r"\S",
        description="A self-contained research question.",
    )
    focus: str | None = Field(
        default=None,
        max_length=500,
        description="Optional angle or constraint, e.g. 'only the User's Sources'.",
    )


def research_brief(question: str, focus: str | None) -> str:
    """The Researcher's whole context."""
    brief = f"Question: {question}"
    return f"{brief}\n\nFocus: {focus}" if focus else brief


class _Recorder:
    """Stores the run as usual and keeps what the result is built from: the
    last assistant message and every ``search_result`` the tools returned."""

    def __init__(self, store: AgentRunStore) -> None:
        self._store = store
        self.answer: list[ContentBlock] = []
        self.results: list[ContentBlock] = []

    async def start(
        self, run_id: str, parent_tool_use_id: str, agent: str, model: str
    ) -> None:
        await self._store.start(run_id, parent_tool_use_id, agent, model)

    async def add_message(
        self,
        run_id: str,
        role: str,
        content: list[ContentBlock],
        metadata: RequestMetadata | None,
    ) -> None:
        if role == "assistant":
            self.answer = content
        else:
            for block in content:
                if block.get("type") == "tool_result":
                    inner: list[ContentBlock] = block.get("content") or []
                    self.results.extend(
                        b for b in inner if b.get("type") == "search_result"
                    )
        await self._store.add_message(run_id, role, content, metadata)

    async def finish(self, run_id: str, status: str) -> None:
        await self._store.finish(run_id, status)


def _brief_and_sources(
    answer: list[ContentBlock], results: list[ContentBlock]
) -> tuple[str, list[ContentBlock]]:
    """The answer's text with citations dropped, and the blocks it cited.

    A Source citation is resolved by ``search_result_index``: the position of
    the cited block among every ``search_result`` in the Researcher's request,
    which is the order ``results`` recorded them in. ``(source, title)`` is not
    unique: size splitting gives two Chunks on one page under one heading.
    """
    text = "".join(b["text"] for b in answer if b.get("type") == "text")
    sources: list[ContentBlock] = []
    seen: set[tuple[str, str] | int] = set()
    for block in answer:
        citations: list[ContentBlock] = block.get("citations") or []
        for citation in citations:
            kind = citation.get("type")
            key: tuple[str, str] | int
            found: ContentBlock | None
            if kind == "search_result_location":
                index: int = citation["search_result_index"]
                key = index
                found = results[index] if 0 <= index < len(results) else None
            elif kind == "web_search_result_location":
                key = (citation["url"], citation["title"])
                found = {
                    "type": "search_result",
                    "source": citation.get("url"),
                    "title": citation.get("title") or citation.get("url"),
                    "content": [{"type": "text", "text": citation.get("cited_text")}],
                    "citations": {"enabled": True},
                }
            else:
                continue
            if found is not None and key not in seen:
                seen.add(key)
                sources.append(found)
    return text, sources


class Research:
    name = "research"
    # Traced as the Researcher's own agent observation, not a tool span.
    trace_kind: ClassVar[SpanKind | None] = None
    description = (
        "Delegate a question that needs several searches across the User's "
        "Sources and the web to a Researcher, which works in a fresh context and "
        "returns a short brief plus the passages it cited. Calls in one response "
        "run in parallel."
    )
    input_model: ClassVar[type[BaseModel]] = ResearchInput

    def __init__(self, runner: SubagentRunner, spec: AgentSpec) -> None:
        self._runner = runner
        self._spec = spec

    async def run(self, tool_input: Any) -> Any:
        """Raises ``ToolError`` for any run that does not complete (error,
        refusal, cap), so the Tutor gets an ``is_error`` result."""
        assert isinstance(tool_input, ResearchInput)
        call = current_call.get()
        if call is None or call.runs is None:
            raise RuntimeError("research must run inside an agent loop with a store")
        recorder = _Recorder(call.runs)
        brief = research_brief(tool_input.question, tool_input.focus)
        status = "failed"
        async for event in self._runner.run(
            self._spec, brief, call.tool_use_id, recorder
        ):
            if isinstance(event, SubagentEndEvent):
                status = event.status
            call.emit(event)
        if status != "completed":
            raise ToolError(RESEARCH_FAILED.format(status=status))
        text, sources = _brief_and_sources(recorder.answer, recorder.results)
        return BlockResult(
            blocks=[{"type": "text", "text": text}, *sources],
            trace={
                "brief": text,
                "sources": [
                    {"source": s["source"], "title": s["title"]} for s in sources
                ],
            },
        )
