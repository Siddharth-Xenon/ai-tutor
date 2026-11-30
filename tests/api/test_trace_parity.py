"""Seam 1: what the Trace reads live (SSE) and on reload (the Conversation)
agrees: the context message, each reply's notice, held results and totals."""

from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from tests.api.conftest import parse_sse, send
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall

API = "/api/v1/conversations"


async def new_conversation(client: httpx.AsyncClient) -> str:
    return (await client.post(API)).json()["id"]


async def detail(client: httpx.AsyncClient, cid: str) -> dict[str, Any]:
    return (await client.get(f"{API}/{cid}")).json()


def explain(concept: str) -> ScriptedReply:
    return ScriptedReply(
        "", tool_calls=[ToolCall("mark_explained", {"concept": concept})]
    )


async def test_the_context_message_streams_first_as_it_was_stored(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        explain("Gradient Descent"), ScriptedReply("Ok."), ScriptedReply("Hi.")
    )
    cid = await new_conversation(client)
    first = parse_sse(await send(client, cid, "Teach me"))

    events = parse_sse(await send(client, cid, "Again"))

    # No Concept yet on the first turn, so no context message was sent.
    assert "context_message" not in [name for name, _ in first]
    name, data = events[0]
    assert name == "context_message"
    assert data["run_id"] is None
    stored = [
        m for m in (await detail(client, cid))["messages"] if m["role"] == "system"
    ]
    assert [data["text"]] == [m["content"][0]["text"] for m in stored]
    assert "Gradient Descent: introduced" in data["text"]


QUIZ = ToolCall(
    "ask_quiz",
    {
        "concept": "Backpropagation",
        "questions": [
            {"prompt": "Which rule?", "options": ["Chain", "Bayes"], "correct_index": 0}
        ],
    },
)


async def test_held_results_stay_in_the_reply_that_asked_the_quiz(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    mark = ToolCall("mark_explained", {"concept": "Backpropagation"}, "mark")
    model.script(ScriptedReply("Let's check.", tool_calls=[mark, QUIZ]))
    cid = await new_conversation(client)
    events = parse_sse(await send(client, cid, "Teach me backprop"))
    streamed = [d["tool_use_id"] for n, d in events if n == "tool_result"]

    # While the Quiz waits, the held result streamed with this reply.
    pending = await detail(client, cid)
    (asked,) = pending["replies"]
    assert streamed == ["mark"]
    assert [b["tool_use_id"] for b in asked["held"]] == streamed

    model.script(ScriptedReply("Well done."))
    quiz_id = pending["pending_quiz"]["tool_use_id"]
    await client.post(
        f"{API}/{cid}/quiz", json={"tool_use_id": quiz_id, "answers": [{"option": 0}]}
    )

    # Answered, it stays there; the answer opens the next reply.
    after = await detail(client, cid)
    asked, answered = after["replies"]
    assert [b["tool_use_id"] for b in asked["held"]] == ["mark"]
    assert answered["quiz_tool_use_id"] == quiz_id
    assert answered["opened_by"] == after["messages"][2]["id"]
    assert answered["held"] == []


class TestToolRoundCap:
    @pytest.fixture
    def settings(self, tmp_path: Path) -> Settings:
        return Settings(
            _env_file=None,  # pyright: ignore[reportCallIssue]
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
            tutor_max_tool_rounds=1,
        )

    async def test_a_capped_reply_keeps_its_notice_on_reload(
        self, client: httpx.AsyncClient, model: ScriptedModelClient
    ) -> None:
        model.script(explain("A"), ScriptedReply("Next."))
        cid = await new_conversation(client)

        events = parse_sse(await send(client, cid, "Go"))
        await send(client, cid, "And?")

        assert ("notice", "tool_round_cap") in [(n, d.get("kind")) for n, d in events]
        capped, after = (await detail(client, cid))["replies"]
        assert capped["notice"] == "tool_round_cap"
        assert after["notice"] is None


async def test_a_model_error_after_tool_results_is_no_tool_step_limit(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(explain("A"), ScriptedReply("", error=RuntimeError("down")))
    cid = await new_conversation(client)

    events = parse_sse(await send(client, cid, "Go"))

    assert "notice" not in [n for n, _ in events]
    (reply,) = (await detail(client, cid))["replies"]
    assert (await detail(client, cid))["messages"][-1]["role"] == "user"
    assert reply["notice"] is None
