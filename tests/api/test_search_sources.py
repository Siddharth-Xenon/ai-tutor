"""Seam 1: ``search_sources`` and the Library in the context message, through
the real app with fakes at the ports."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.container import Container, build_container
from app.main import create_app, prepare
from tests.api.conftest import parse_sse, send
from tests.fakes.extractor import FakeExtractor, fake_document
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall
from tests.fakes.vectors import FakeEmbedder, FakeVectorStore

LECTURE = fake_document(
    [
        "# Closures\n\nA closure captures variables from its enclosing scope.",
        "## Hoisting\n\nDeclarations move to the top of their scope.",
    ]
)


@pytest.fixture
def model() -> ScriptedModelClient:
    return ScriptedModelClient()


@pytest.fixture
def extractor() -> FakeExtractor:
    return FakeExtractor()


@pytest.fixture
async def container(
    tmp_path: Path, model: ScriptedModelClient, extractor: FakeExtractor
) -> AsyncIterator[Container]:
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        upload_dir=str(tmp_path / "uploads"),
        visibility_timeout_s=0.5,
    )
    built = build_container(
        settings,
        model_client=model,
        extractor=extractor,
        embedder=FakeEmbedder(),
        vector_store=FakeVectorStore(),
    )
    await prepare(built)
    yield built
    await built.database.dispose()


@pytest.fixture
async def client(container: Container) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def upload(
    client: httpx.AsyncClient, name: str = "lecture3.pdf", data: bytes = LECTURE
) -> None:
    response = await client.post(
        "/api/v1/sources", files={"file": (name, data, "application/pdf")}
    )
    assert response.status_code == 202


async def new_conversation(client: httpx.AsyncClient) -> str:
    return (await client.post("/api/v1/conversations")).json()["id"]


def search(query: str, k: int | None = None) -> ScriptedReply:
    tool_input: dict[str, Any] = {"query": query}
    if k is not None:
        tool_input["k"] = k
    return ScriptedReply("", tool_calls=[ToolCall("search_sources", tool_input)])


def tool_result_sent(model: ScriptedModelClient) -> dict[str, Any]:
    last = model.requests[-1].messages[-1]
    (block,) = [b for b in last["content"] if b["type"] == "tool_result"]
    return block


async def test_search_returns_cited_search_result_blocks(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    await upload(client)
    model.script(search("what does a closure capture", k=1), ScriptedReply("Done."))
    conversation = await new_conversation(client)

    await send(client, conversation, "Explain closures from my notes")

    block = tool_result_sent(model)
    assert "is_error" not in block
    (result,) = block["content"]
    assert result["type"] == "search_result"
    assert result["source"] == "lecture3.pdf p.1"
    assert result["title"] == "Closures"
    assert result["citations"] == {"enabled": True}
    assert "captures variables" in result["content"][0]["text"]
    # The search_sources tool is offered to the model.
    assert "search_sources" in [t["name"] for t in model.requests[0].tools]


async def test_search_defaults_to_five_and_rejects_k_out_of_range(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    await upload(client)
    model.script(search("closure", k=11), search("scope"), ScriptedReply("Done."))
    conversation = await new_conversation(client)

    await send(client, conversation, "Search")

    first = model.requests[1].messages[-1]["content"][0]
    assert first["is_error"] is True
    second = tool_result_sent(model)
    # Only two Chunks exist, so the default of five returns both.
    assert sorted(r["source"] for r in second["content"]) == [
        "lecture3.pdf p.1",
        "lecture3.pdf p.2",
    ]


async def test_search_ignores_sources_that_are_not_ready(
    client: httpx.AsyncClient, model: ScriptedModelClient, extractor: FakeExtractor
) -> None:
    await upload(client)
    extractor.fail_next = RuntimeError("boom")
    await upload(client, "broken.pdf", fake_document(["# Closures\n\nclosure"]))
    sources = (await client.get("/api/v1/sources")).json()
    assert sorted(s["status"] for s in sources) == ["failed", "ready"]
    model.script(search("closure"), ScriptedReply("Done."))
    conversation = await new_conversation(client)

    await send(client, conversation, "Search")

    sources_seen = {r["source"] for r in tool_result_sent(model)["content"]}
    assert all(s.startswith("lecture3.pdf") for s in sources_seen)


async def test_search_with_an_empty_library_says_nothing_was_found(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(search("closure"), ScriptedReply("Done."))
    conversation = await new_conversation(client)

    body = await send(client, conversation, "Search")

    (result,) = tool_result_sent(model)["content"]
    assert result["type"] == "text"
    assert "nothing" in result["text"].lower()
    # The Trace shows the query's outcome.
    events = [e for e in parse_sse(body) if e[0] == "tool_result"]
    assert events


async def test_trace_shows_the_chunks_a_search_returned(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    await upload(client)
    model.script(search("closure", k=1), ScriptedReply("Done."))
    conversation = await new_conversation(client)

    body = await send(client, conversation, "Search")

    (event,) = [data for name, data in parse_sse(body) if name == "tool_result"]
    (hit,) = event["content"]
    assert hit["source"] == "lecture3.pdf p.1"
    assert "captures variables" in hit["text"]


async def test_context_message_lists_ready_source_titles(
    client: httpx.AsyncClient, model: ScriptedModelClient, extractor: FakeExtractor
) -> None:
    await upload(client)
    extractor.fail_next = RuntimeError("boom")
    await upload(client, "broken.pdf", fake_document(["x"]))
    model.script(ScriptedReply("Hi."))
    conversation = await new_conversation(client)

    await send(client, conversation, "Hello")

    messages = (await client.get(f"/api/v1/conversations/{conversation}")).json()[
        "messages"
    ]
    (context,) = [m["content"][0]["text"] for m in messages if m["role"] == "system"]
    assert "lecture3.pdf" in context
    assert "broken.pdf" not in context


def test_tutor_prompt_carries_the_knowledge_policy() -> None:
    from app.services.tutor.specs import load_prompt

    prompt = load_prompt("tutor")
    assert "search_sources" in prompt
    assert "web_search" in prompt
    assert "own knowledge" in prompt.lower()
