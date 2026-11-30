"""``search_sources``: the Tutor searches the Library and cites what it finds."""

from typing import Any, ClassVar

from pydantic import BaseModel, Field

from app.core.ports import ContentBlock, SpanKind
from app.services.agent.tool import BlockResult
from app.services.rag.retrieval import LibrarySearch, Passage

NOTHING_FOUND = "Nothing found in the User's Sources for this query."


class SearchSourcesInput(BaseModel):
    query: str = Field(
        min_length=1,
        max_length=500,
        pattern=r"\S",
        description="What to look for, phrased as the passage would say it.",
    )
    k: int = Field(default=5, ge=1, le=10, description="How many passages.")


def search_result(source: str, title: str, text: str) -> ContentBlock:
    """A ``search_result`` block the Tutor can cite natively."""
    return {
        "type": "search_result",
        "source": source,
        "title": title,
        "content": [{"type": "text", "text": text}],
        "citations": {"enabled": True},
    }


def citation_source(passage: Passage) -> str:
    return f"{passage.filename} p.{passage.page}"


class SearchSources:
    name = "search_sources"
    trace_kind: ClassVar[SpanKind] = "retriever"
    description = (
        "Search the User's uploaded Sources (their Library) and return the most "
        "relevant passages, each citable at page level. Use it when the User "
        "refers to their material or the context message lists a Source that "
        "likely covers the topic. Returns nothing found when no passage matches."
    )
    input_model: ClassVar[type[BaseModel]] = SearchSourcesInput

    def __init__(self, library: LibrarySearch) -> None:
        self._library = library

    async def run(self, tool_input: Any) -> Any:
        assert isinstance(tool_input, SearchSourcesInput)
        passages = await self._library.search(tool_input.query, tool_input.k)
        if not passages:
            return BlockResult(
                blocks=[{"type": "text", "text": NOTHING_FOUND}], trace=NOTHING_FOUND
            )
        blocks = [
            search_result(
                citation_source(p), " > ".join(p.heading_path) or p.filename, p.text
            )
            for p in passages
        ]
        trace = [
            {
                "source": citation_source(p),
                "title": " > ".join(p.heading_path),
                "score": round(p.score, 4),
                "text": p.text,
            }
            for p in passages
        ]
        return BlockResult(blocks=blocks, trace=trace)
