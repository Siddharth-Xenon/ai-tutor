"""Seam 1: the ``web_search`` server tool and the ``pause_turn`` stop reason."""

from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.ports import ContentBlock
from tests.api.conftest import parse_sse, send
from tests.fakes.model import ScriptedModelClient, ScriptedReply


async def new_conversation(client: httpx.AsyncClient) -> str:
    return (await client.post("/api/v1/conversations")).json()["id"]


async def stored(client: httpx.AsyncClient, conversation_id: str) -> list[Any]:
    body = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    return body["messages"]


def search(query: str, srv_id: str = "srvtoolu_01") -> list[ContentBlock]:
    """A ``server_tool_use`` block and its ``web_search_tool_result``."""
    return [
        {
            "type": "server_tool_use",
            "id": srv_id,
            "name": "web_search",
            "input": {"query": query},
        },
        {
            "type": "web_search_tool_result",
            "tool_use_id": srv_id,
            "content": [
                {
                    "type": "web_search_result",
                    "url": "https://python.org/downloads",
                    "title": "Python Releases",
                    "encrypted_content": "abc",
                    "page_age": "2 days ago",
                }
            ],
        },
    ]


async def test_web_search_is_offered_as_a_server_tool(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("Hi."))
    await send(client, await new_conversation(client), "Hello")

    tools = {t["name"]: t for t in model.requests[0].tools}
    assert tools["web_search"] == {
        "type": "web_search_20260209",
        "name": "web_search",
    }


async def test_server_tool_events_show_each_query_and_its_results(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("Python 3.15 is out.", blocks=search("latest python")))

    events = parse_sse(await send(client, await new_conversation(client), "News?"))

    (server,) = [d for n, d in events if n == "server_tool"]
    assert server["name"] == "web_search"
    assert server["input"] == {"query": "latest python"}
    assert server["results"] == [
        {"url": "https://python.org/downloads", "title": "Python Releases"}
    ]
    # A server tool is run by the API: no client tool call or result.
    assert "tool_call" not in [n for n, _ in events]
    assert len(model.requests) == 1


async def test_pause_turn_resends_with_no_extra_message_and_the_reply_continues(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("Searching.", stop_reason="pause_turn", blocks=search("q")),
        ScriptedReply(" Found it."),
    )
    conversation = await new_conversation(client)

    events = parse_sse(await send(client, conversation, "Go"))

    text = "".join(d["text"] for n, d in events if n == "text_delta")
    assert text == "Searching. Found it."
    assert events[-1] == ("turn_end", {"run_id": None, "stop_reason": "end_turn"})
    assert len(model.requests) == 2
    first, second = model.requests
    # The paused response is replayed as the last message, nothing after it.
    assert len(second.messages) == len(first.messages) + 1
    assert second.messages[-1]["role"] == "assistant"
    roles = [m["role"] for m in await stored(client, conversation)]
    assert roles == ["user", "assistant", "assistant"]


class TestPauseTurnCap:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"tutor_max_tool_rounds": 2})

    async def test_a_model_that_keeps_pausing_stops_at_the_tool_round_cap(
        self, client: httpx.AsyncClient, model: ScriptedModelClient
    ) -> None:
        model.script(
            *(
                ScriptedReply(
                    "Searching.", stop_reason="pause_turn", blocks=search("q")
                )
                for _ in range(3)
            )
        )
        conversation = await new_conversation(client)

        events = parse_sse(await send(client, conversation, "Go"))

        assert len(model.requests) == 2
        assert [d["kind"] for n, d in events if n == "notice"] == ["tool_round_cap"]
        assert events[-1] == ("turn_end", {"run_id": None, "stop_reason": "pause_turn"})
        # The paused reply is the tail, so Retry can resume it later.
        roles = [m["role"] for m in await stored(client, conversation)]
        assert roles == ["user", "assistant", "assistant"]
        # The reload shows the notice too, though no tool results are stored.
        detail = (await client.get(f"/api/v1/conversations/{conversation}")).json()
        assert [r["notice"] for r in detail["replies"]] == ["tool_round_cap"]


async def test_web_results_are_stored_but_never_indexed_as_sources(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("Done.", blocks=search("q")))
    conversation = await new_conversation(client)
    await send(client, conversation, "Go")

    messages = await stored(client, conversation)
    types = [b["type"] for b in messages[1]["content"]]
    assert "web_search_tool_result" in types
    # Exact blocks (ADR-0002): replayed unchanged on the next request.
    model.script(ScriptedReply("Again."))
    await send(client, conversation, "More")
    assert model.requests[1].messages[1]["content"] == messages[1]["content"]
