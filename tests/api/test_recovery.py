"""Seam 1: Stop, Retry and recovery, one test per failure-table row."""

import asyncio
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from app.services.agent.tool import Tool
from tests.api.conftest import parse_sse, send
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall


async def new_conversation(client: httpx.AsyncClient) -> str:
    return (await client.post("/api/v1/conversations")).json()["id"]


async def stored(client: httpx.AsyncClient, conversation_id: str) -> list[Any]:
    body = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    return body["messages"]


class _Empty(BaseModel):
    pass


class _Hang:
    """A tool that never returns until cancelled; records what happened."""

    name = "hang"
    description = "Never finishes."
    input_model = _Empty

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = False
        self.runs = 0

    async def run(self, _: BaseModel) -> Any:
        self.runs += 1
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise


@pytest.fixture
def hang() -> _Hang:
    return _Hang()


@pytest.fixture
def extra_tools(hang: _Hang) -> Sequence[Tool]:
    return (hang,)  # type: ignore[return-value]


async def drop_request(
    client: httpx.AsyncClient, conversation_id: str, started: asyncio.Event
) -> None:
    """Send a message and drop the request once ``started`` is set: what Stop,
    a disconnect and a crash all look like to the server."""
    request = asyncio.create_task(send(client, conversation_id, "Go"))
    await asyncio.wait_for(started.wait(), timeout=2)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request


async def test_stop_mid_tool_cancels_the_run_at_once(
    client: httpx.AsyncClient, model: ScriptedModelClient, hang: _Hang
) -> None:
    model.script(ScriptedReply("Working.", tool_calls=[ToolCall("hang", {}, "t1")]))
    conversation_id = await new_conversation(client)

    await drop_request(client, conversation_id, hang.started)

    assert hang.cancelled
    roles = [m["role"] for m in await stored(client, conversation_id)]
    assert roles == ["user", "assistant"]


async def test_crash_mid_turn_is_repaired_and_the_next_message_works(
    client: httpx.AsyncClient, model: ScriptedModelClient, hang: _Hang
) -> None:
    model.script(ScriptedReply("Working.", tool_calls=[ToolCall("hang", {}, "t1")]))
    conversation_id = await new_conversation(client)
    await drop_request(client, conversation_id, hang.started)

    model.script(ScriptedReply("Sorry, that was interrupted."))
    events = parse_sse(await send(client, conversation_id, "Still there?"))

    assert events[-1][0] == "turn_end"
    assert hang.runs == 1  # never re-run automatically
    sent = model.requests[-1].messages
    assert [m["role"] for m in sent] == ["user", "assistant", "user", "user"]
    repair = sent[2]["content"]
    assert len(repair) == 1
    assert repair[0]["type"] == "tool_result"
    assert repair[0]["tool_use_id"] == "t1"
    assert repair[0]["is_error"] is True
    assert "interrupted" in repair[0]["content"]
    assert sent[3]["content"] == [{"type": "text", "text": "Still there?"}]
    roles = [m["role"] for m in await stored(client, conversation_id)]
    assert roles == ["user", "assistant", "user", "user", "assistant"]


async def test_stop_while_streaming_discards_the_in_flight_response(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    started = asyncio.Event()
    model.script(ScriptedReply("Half a reply", hold=started))
    conversation_id = await new_conversation(client)

    await drop_request(client, conversation_id, started)

    roles = [m["role"] for m in await stored(client, conversation_id)]
    assert roles == ["user"]


async def test_max_tokens_tool_calls_are_repaired_on_the_next_run(
    client: httpx.AsyncClient, model: ScriptedModelClient, hang: _Hang
) -> None:
    model.script(
        ScriptedReply(
            "Cut", stop_reason="max_tokens", tool_calls=[ToolCall("hang", {}, "t9")]
        ),
        ScriptedReply("Carrying on."),
    )
    conversation_id = await new_conversation(client)
    await send(client, conversation_id, "One")

    await send(client, conversation_id, "Two")

    assert hang.runs == 0
    repair = model.requests[-1].messages[2]["content"]
    assert repair[0]["tool_use_id"] == "t9"
    assert repair[0]["is_error"] is True


async def test_retry_reruns_from_stored_history_and_adds_no_message(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("", error=RuntimeError("down")),
        ScriptedReply("Back again."),
    )
    conversation_id = await new_conversation(client)
    first = parse_sse(await send(client, conversation_id, "Hi"))
    assert [n for n, _ in first] == ["error"]

    response = await client.post(f"/api/v1/conversations/{conversation_id}/retry")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert parse_sse(response.text)[-1][0] == "turn_end"
    assert model.requests[-1].messages == model.requests[0].messages
    messages = await stored(client, conversation_id)
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["content"][-1] == {"type": "text", "text": "Back again."}


async def test_retry_on_unknown_conversation_is_a_404(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post("/api/v1/conversations/nope/retry")

    assert response.status_code == 404


async def test_new_message_after_a_failed_turn_sends_both_user_messages(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    # Spike 05 Q1b: consecutive user-role messages are accepted as they are.
    model.script(ScriptedReply("", error=RuntimeError("down")), ScriptedReply("Ok."))
    conversation_id = await new_conversation(client)
    await send(client, conversation_id, "First")

    await send(client, conversation_id, "Second")

    assert [m["role"] for m in model.requests[-1].messages] == ["user", "user"]
