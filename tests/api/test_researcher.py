"""Seam 1: the Tutor delegates research to Researcher Subagents."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.ports import ContentBlock, ModelRequest, ModelStreamEvent
from tests.api.conftest import parse_sse, send
from tests.fakes.extractor import fake_document
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall

API = "/api/v1/conversations"

SEARCH_RESULT: ContentBlock = {
    "type": "search_result",
    "source": "lecture3.pdf p.2",
    "title": "Closures",
    "content": [{"type": "text", "text": "A closure captures its scope."}],
    "citations": {"enabled": True},
}
LECTURE = fake_document(
    [
        "# Functions\n\nA function maps inputs to outputs.",
        "# Closures\n\nA closure captures its scope.",
    ]
)


def cited_brief() -> list[ContentBlock]:
    """The Researcher's final answer: text citing one Source and one web page."""
    return [
        {"type": "text", "text": "Closures keep their scope "},
        {
            "type": "text",
            "text": "because they capture it",
            "citations": [
                {
                    "type": "search_result_location",
                    "source": "lecture3.pdf p.2",
                    "title": "Closures",
                    "cited_text": "A closure captures its scope.",
                    # search_sources returns page 1, then page 2 (SEARCH_RESULT).
                    "search_result_index": 1,
                    "start_block_index": 0,
                    "end_block_index": 1,
                },
                {
                    "type": "web_search_result_location",
                    "url": "https://mdn.dev/closures",
                    "title": "MDN Closures",
                    "cited_text": "Closures bundle a function with its lexical scope.",
                    "encrypted_index": "x",
                },
            ],
        },
        {"type": "text", "text": "."},
    ]


class GatedModel(ScriptedModelClient):
    """Holds each Researcher's first request at ``barrier``: two runs pass it
    only when both are in flight at once."""

    barrier: asyncio.Barrier | None = None

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        researcher = request.system.startswith("You are the Researcher")
        if self.barrier is not None and researcher and len(request.messages) == 1:
            await asyncio.wait_for(self.barrier.wait(), timeout=5)
        async for event in super().stream(request):
            yield event


@pytest.fixture
def model() -> GatedModel:
    return GatedModel()


def research(question: str, focus: str | None = None) -> ToolCall:
    tool_input: dict[str, Any] = {"question": question}
    if focus is not None:
        tool_input["focus"] = focus
    return ToolCall("research", tool_input)


async def converse(client: httpx.AsyncClient, text: str) -> tuple[str, str]:
    cid = (await client.post(API)).json()["id"]
    return cid, await send(client, cid, text)


def result_for(model: ScriptedModelClient, tool_use_id: str) -> ContentBlock:
    blocks = model.requests[-1].messages[-1]["content"]
    return next(b for b in blocks if b.get("tool_use_id") == tool_use_id)


def researcher_replies() -> list[ScriptedReply]:
    """Search the Library, get two results, cite one of them and the web."""
    return [
        ScriptedReply(
            "", tool_calls=[ToolCall("search_sources", {"query": "closures"})]
        ),
        ScriptedReply("", blocks=cited_brief()),
    ]


@pytest.fixture
async def library_results(client: httpx.AsyncClient) -> None:
    """A ready Source whose two Chunks ``search_sources`` returns, uploaded
    through the fake extractor, embedder and store: page 2 is
    ``SEARCH_RESULT``, page 1 a result the brief does not cite."""
    response = await client.post(
        "/api/v1/sources",
        files={"file": ("lecture3.pdf", LECTURE, "application/pdf")},
    )
    assert response.status_code == 202
    (source,) = (await client.get("/api/v1/sources")).json()
    assert source["status"] == "ready"


@pytest.mark.usefixtures("library_results")
async def test_research_runs_an_isolated_researcher_and_returns_a_stripped_brief(
    client: httpx.AsyncClient, model: ScriptedModelClient, settings: Settings
) -> None:
    model.script(
        ScriptedReply(
            "Let me look.",
            tool_calls=[research("How do closures work?", focus="scope")],
        ),
        *researcher_replies(),
        ScriptedReply("Here is what I found."),
    )

    cid, body = await converse(client, "Explain closures in depth")

    researcher = model.requests[1]
    assert len(researcher.messages) == 1
    brief = researcher.messages[0]["content"][0]["text"]
    assert "How do closures work?" in brief
    assert "Focus: scope" in brief
    assert "Explain closures in depth" not in json.dumps(researcher.messages)
    assert [t["name"] for t in researcher.tools] == ["search_sources", "web_search"]
    assert researcher.effort == settings.researcher_effort == "low"
    assert researcher.model == settings.researcher_model

    tool_use_id = next(d for n, d in parse_sse(body) if n == "tool_call")["id"]
    result = result_for(model, tool_use_id)
    assert not result.get("is_error")
    text, *sources = result["content"]
    # Plain text: citation data stripped, the cited words kept.
    assert text == {
        "type": "text",
        "text": "Closures keep their scope because they capture it.",
    }
    assert sources == [
        SEARCH_RESULT,
        {
            "type": "search_result",
            "source": "https://mdn.dev/closures",
            "title": "MDN Closures",
            "content": [
                {
                    "type": "text",
                    "text": "Closures bundle a function with its lexical scope.",
                }
            ],
            "citations": {"enabled": True},
        },
    ]

    events = parse_sse(body)
    names = [n for n, _ in events]
    start, end = names.index("subagent_start"), names.index("subagent_end")
    assert events[start][1]["agent"] == "researcher"
    assert events[start][1]["parent_tool_use_id"] == tool_use_id
    assert events[end][1]["status"] == "completed"
    run_id = events[start][1]["run_id"]
    assert all(d["run_id"] == run_id for _, d in events[start : end + 1])

    runs = (await client.get(f"{API}/{cid}")).json()["agent_runs"]
    assert [(r["agent"], r["status"]) for r in runs] == [("researcher", "completed")]


async def test_research_cites_the_chunk_at_the_cited_index_when_two_share_a_title(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    # One section too long for one Chunk: size splitting gives two Chunks with
    # the same page and heading, so the same (source, title).
    capture = " ".join(["Closures capture their lexical scope."] * 100)
    memory = " ".join(["Garbage collection frees unreachable memory."] * 100)
    long_page = fake_document([f"# Closures\n\n{capture}\n\n{memory}"])
    response = await client.post(
        "/api/v1/sources",
        files={"file": ("long.pdf", long_page, "application/pdf")},
    )
    assert response.status_code == 202
    model.script(
        ScriptedReply("", tool_calls=[research("What do closures capture?")]),
        ScriptedReply(
            "", tool_calls=[ToolCall("search_sources", {"query": "closures capture"})]
        ),
        ScriptedReply(
            "",
            blocks=[
                {
                    "type": "text",
                    "text": "Closures capture their scope.",
                    "citations": [
                        {
                            "type": "search_result_location",
                            "source": "long.pdf p.1",
                            "title": "Closures",
                            "cited_text": "Closures capture their lexical scope.",
                            "search_result_index": 0,
                            "start_block_index": 0,
                            "end_block_index": 1,
                        }
                    ],
                }
            ],
        ),
        ScriptedReply("Here is what I found."),
    )

    _, body = await converse(client, "What do closures capture?")

    # What the Researcher saw when it answered: both Chunks, one key.
    seen = [
        r
        for b in model.requests[2].messages[-1]["content"]
        if b["type"] == "tool_result"
        for r in b["content"]
    ]
    assert len(seen) == 2
    assert {(r["source"], r["title"]) for r in seen} == {("long.pdf p.1", "Closures")}
    assert seen[0] != seen[1]
    tool_use_id = next(d for n, d in parse_sse(body) if n == "tool_call")["id"]
    _, *sources = result_for(model, tool_use_id)["content"]
    assert sources == [seen[0]]
    assert "Garbage" not in sources[0]["content"][0]["text"]


@pytest.mark.usefixtures("library_results")
async def test_research_calls_in_one_response_run_in_parallel(
    client: httpx.AsyncClient, model: GatedModel
) -> None:
    model.barrier = asyncio.Barrier(2)
    model.script(
        ScriptedReply("", tool_calls=[research("Closures?"), research("Hoisting?")]),
        ScriptedReply("Brief A."),
        ScriptedReply("Brief B."),
        ScriptedReply("Done."),
    )

    _, body = await converse(client, "Compare closures and hoisting")

    names = [n for n, _ in parse_sse(body)]
    starts = [i for i, n in enumerate(names) if n == "subagent_start"]
    ends = [i for i, n in enumerate(names) if n == "subagent_end"]
    assert len(starts) == 2
    # Both runs start before either ends.
    assert max(starts) < min(ends)
    briefs = sorted(
        b["content"][0]["text"]
        for b in model.requests[-1].messages[-1]["content"]
        if b["type"] == "tool_result"
    )
    assert briefs == ["Brief A.", "Brief B."]


@pytest.mark.parametrize(
    ("replies", "status"),
    [
        ([ScriptedReply("", error=RuntimeError("boom"))], "failed"),
        ([ScriptedReply("No.", stop_reason="refusal")], "refused"),
        (
            [
                ScriptedReply("", tool_calls=[ToolCall("search_sources", {"k": 99})])
                for _ in range(8)
            ],
            "capped",
        ),
    ],
    ids=["error", "refusal", "cap"],
)
async def test_a_failed_researcher_becomes_an_error_result(
    client: httpx.AsyncClient,
    model: ScriptedModelClient,
    replies: list[ScriptedReply],
    status: str,
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[research("Closures?")]),
        *replies,
        ScriptedReply("I could not research that."),
    )

    cid, body = await converse(client, "Research closures")

    tool_use_id = next(d for n, d in parse_sse(body) if n == "tool_call")["id"]
    result = result_for(model, tool_use_id)
    assert result["is_error"] is True
    assert "Researcher" in result["content"][0]["text"]
    runs = (await client.get(f"{API}/{cid}")).json()["agent_runs"]
    assert [r["status"] for r in runs] == [status]
