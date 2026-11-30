"""Seam 1: drive Conversations through the real app with a scripted model."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.container import build_container
from app.main import create_app
from tests.fakes.model import ScriptedModelClient, ScriptedReply


@pytest.fixture
def model() -> ScriptedModelClient:
    return ScriptedModelClient()


@pytest.fixture
async def client(
    tmp_path: Path, model: ScriptedModelClient
) -> AsyncIterator[httpx.AsyncClient]:
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
    )
    container = build_container(settings, model_client=model)
    app = create_app(container)
    await container.database.create_all()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await container.database.dispose()


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for frame in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in frame.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


async def send(client: httpx.AsyncClient, conversation_id: str, text: str) -> str:
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages", json={"text": text}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return response.text


async def test_reply_streams_as_text_deltas_and_ends_with_turn_end(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("A **closure** captures variables.", chunks=3))
    conversation = (await client.post("/api/v1/conversations")).json()

    events = parse_sse(await send(client, conversation["id"], "What is a closure?"))

    names = [name for name, _ in events]
    assert names == ["text_delta"] * 3 + ["turn_end"]
    assert "".join(d["text"] for n, d in events if n == "text_delta") == (
        "A **closure** captures variables."
    )
    assert all(data["run_id"] is None for _, data in events)


async def test_reopened_conversation_holds_exact_blocks_and_request_metadata(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply(
            "Hello!",
            usage={
                "input_tokens": 1_000_000,
                "output_tokens": 100_000,
                "cache_read_input_tokens": 1_000_000,
                "cache_creation_input_tokens": 0,
            },
        )
    )
    conversation = (await client.post("/api/v1/conversations")).json()
    await send(client, conversation["id"], "Hi")

    reopened = (await client.get(f"/api/v1/conversations/{conversation['id']}")).json()

    user, assistant = reopened["messages"]
    assert user["role"] == "user"
    assert user["content"] == [{"type": "text", "text": "Hi"}]
    assert assistant["role"] == "assistant"
    assert assistant["content"] == [
        {"type": "thinking", "thinking": "Plan the reply.", "signature": "x"},
        {"type": "text", "text": "Hello!"},
    ]
    meta = assistant["request"]
    assert meta["model"] == "deepseek-v4-pro"
    assert meta["stop_reason"] == "end_turn"
    assert meta["usage"]["output_tokens"] == 100_000
    assert meta["time_to_first_token_ms"] >= 0
    assert meta["total_ms"] >= meta["time_to_first_token_ms"]
    # deepseek-v4-pro peak prices: $1.32 per 1M input, $3.96 per 1M output
    # (100k -> $0.396), $0.044 per 1M cache reads.
    assert meta["cost_usd"] == pytest.approx(1.32 + 0.396 + 0.044)
    assert user["request"] is None


async def test_conversations_are_listed_newest_first_and_titled_from_first_message(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("One."), ScriptedReply("Two."), ScriptedReply("Three."))
    first = (await client.post("/api/v1/conversations")).json()
    second = (await client.post("/api/v1/conversations")).json()
    await send(client, first["id"], "Explain   recursion\nwith an example")
    await send(client, first["id"], "And tail calls?")
    await send(client, second["id"], "x" * 200)

    listed = (await client.get("/api/v1/conversations")).json()

    assert [c["id"] for c in listed] == [second["id"], first["id"]]
    assert listed[1]["title"] == "Explain recursion with an example"
    assert len(listed[0]["title"]) <= 60
    assert listed[0]["title"].endswith("…")


async def test_history_is_replayed_to_the_model_with_cached_system_prompt(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("First."), ScriptedReply("Second."))
    conversation = (await client.post("/api/v1/conversations")).json()
    await send(client, conversation["id"], "One")
    await send(client, conversation["id"], "Two")

    second = model.requests[1]
    assert [m["role"] for m in second.messages] == ["user", "assistant", "user"]
    assert second.messages[1]["content"][1] == {"type": "text", "text": "First."}
    assert second.effort == "medium"
    assert second.system.strip()


async def test_model_failure_streams_error_and_keeps_history_at_last_complete_message(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("", error=RuntimeError("upstream exploded")))
    conversation = (await client.post("/api/v1/conversations")).json()

    events = parse_sse(await send(client, conversation["id"], "Hi"))

    assert [name for name, _ in events] == ["error"]
    assert "upstream exploded" not in json.dumps(events)
    reopened = (await client.get(f"/api/v1/conversations/{conversation['id']}")).json()
    assert [m["role"] for m in reopened["messages"]] == ["user"]


async def test_unknown_conversation_is_a_structured_404(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/api/v1/conversations/nope/messages", json={"text": "Hi"}
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "conversation_not_found"


async def test_blank_message_is_rejected(client: httpx.AsyncClient) -> None:
    conversation = (await client.post("/api/v1/conversations")).json()

    response = await client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"text": "  "}
    )

    assert response.status_code == 422
