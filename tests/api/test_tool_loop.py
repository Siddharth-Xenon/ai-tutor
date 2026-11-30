"""Seam 1: the client-tool loop and ``mark_explained``, through the real app."""

import asyncio
import sqlite3
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from app.core.config import Settings
from app.services.agent.tool import Tool
from tests.api.conftest import parse_sse, send
from tests.api.test_quiz import quiz
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall


async def new_conversation(client: httpx.AsyncClient) -> str:
    return (await client.post("/api/v1/conversations")).json()["id"]


async def stored(client: httpx.AsyncClient, conversation_id: str) -> list[Any]:
    body = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    return body["messages"]


def explain(*concepts: str) -> list[ToolCall]:
    return [ToolCall("mark_explained", {"concept": c}) for c in concepts]


# ---------------------------------------------------------------------------
# Probe tools, added beside the Tutor's own through the container.
# ---------------------------------------------------------------------------
class _Empty(BaseModel):
    pass


class _Rendezvous:
    """Two tools that each wait for the other to start: they only finish when
    run concurrently."""

    def __init__(self) -> None:
        self.started: dict[str, asyncio.Event] = {
            "left": asyncio.Event(),
            "right": asyncio.Event(),
        }

    def tool(self, name: str, other: str) -> Tool:
        rendezvous = self

        class Waiter:
            description = "Waits for its partner."
            input_model = _Empty

            async def run(self, _: BaseModel) -> Any:
                rendezvous.started[name].set()
                await asyncio.wait_for(rendezvous.started[other].wait(), timeout=2)
                return {"done": name}

        waiter = Waiter()
        waiter.name = name  # type: ignore[attr-defined]
        return waiter  # type: ignore[return-value]


class _Boom:
    name = "boom"
    description = "Always fails."
    input_model = _Empty

    async def run(self, _: BaseModel) -> Any:
        raise RuntimeError("secret internals")


# ---------------------------------------------------------------------------
# Tool definitions on the request
# ---------------------------------------------------------------------------
async def test_tools_are_offered_with_eager_streaming_and_never_forced(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("Hi."))
    await send(client, await new_conversation(client), "Hello")

    request = model.requests[0]
    tools = {t["name"]: t for t in request.tools}
    assert "mark_explained" in tools
    assert tools["mark_explained"]["eager_input_streaming"] is True
    assert tools["mark_explained"]["input_schema"]["required"] == ["concept"]
    # Only the Grader forces a tool (ADR-0007); the Tutor chooses its own.
    assert request.tool_choice is None


# ---------------------------------------------------------------------------
# mark_explained and the tool_use stop reason
# ---------------------------------------------------------------------------
async def test_two_concepts_marked_in_one_response_return_in_one_message(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("Both ideas:", tool_calls=explain("Gradient Descent", "Loss")),
        ScriptedReply("Done."),
    )
    conversation = await new_conversation(client)

    events = parse_sse(await send(client, conversation, "Explain training"))

    calls = [d for n, d in events if n == "tool_call"]
    results = [d for n, d in events if n == "tool_result"]
    assert [c["name"] for c in calls] == ["mark_explained", "mark_explained"]
    assert {r["tool_use_id"] for r in results} == {c["id"] for c in calls}
    assert all(r["is_error"] is False for r in results)
    assert sorted(r["content"]["concept"] for r in results) == [
        "Gradient Descent",
        "Loss",
    ]
    assert all(r["content"]["mastery"] == "introduced" for r in results)
    assert events[-1][0] == "turn_end"

    roles = [m["role"] for m in await stored(client, conversation)]
    assert roles == ["user", "assistant", "user", "assistant"]
    results_message = (await stored(client, conversation))[2]["content"]
    assert [b["type"] for b in results_message] == ["tool_result", "tool_result"]
    # The second request replays the results in one user-role message.
    assert model.requests[1].messages[-1]["content"] == results_message


async def test_mark_explained_keeps_first_spelling_and_never_lowers_mastery(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("", tool_calls=explain("Back Propagation")),
        ScriptedReply("Ok."),
        ScriptedReply("", tool_calls=explain("  back   PROPAGATION ")),
        ScriptedReply("Again."),
    )
    conversation = await new_conversation(client)
    await send(client, conversation, "One")

    events = parse_sse(await send(client, conversation, "Two"))

    (result,) = [d for n, d in events if n == "tool_result"]
    assert result["content"] == {
        "concept": "Back Propagation",
        "mastery": "introduced",
    }


@pytest.mark.parametrize(
    ("correct_answers", "mastery"), [(1, "practicing"), (2, "mastered")]
)
async def test_mark_explained_never_lowers_practicing_or_mastered(
    client: httpx.AsyncClient,
    model: ScriptedModelClient,
    correct_answers: int,
    mastery: str,
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[quiz("Back Propagation", n=correct_answers)])
    )
    conversation = await new_conversation(client)
    events = parse_sse(await send(client, conversation, "Quiz me"))
    tool_use_id = events[-1][1]["tool_use_id"]
    model.script(ScriptedReply("Well done."))
    await client.post(
        f"/api/v1/conversations/{conversation}/quiz",
        json={
            "tool_use_id": tool_use_id,
            "answers": [{"option": 0}] * correct_answers,
        },
    )
    model.script(
        ScriptedReply("", tool_calls=explain("back propagation")),
        ScriptedReply("Recap done."),
    )

    events = parse_sse(await send(client, conversation, "Recap it"))

    (result,) = [d for n, d in events if n == "tool_result"]
    assert result["content"] == {"concept": "Back Propagation", "mastery": mastery}


def learning_events(settings: Settings) -> list[tuple[Any, ...]]:
    # No API lists Learning Events yet, so read the rows directly.
    db = settings.database_url.removeprefix("sqlite+aiosqlite:///")
    with sqlite3.connect(db) as conn:
        return conn.execute(
            "SELECT concept_key, kind, origin, correct, tool_use_id"
            " FROM learning_events"
        ).fetchall()


async def test_mark_explained_records_an_explained_event_from_the_tutor(
    client: httpx.AsyncClient, model: ScriptedModelClient, settings: Settings
) -> None:
    model.script(ScriptedReply("", tool_calls=explain("Back Propagation")))
    model.script(ScriptedReply("Ok."))

    await send(client, await new_conversation(client), "Teach me")

    assert learning_events(settings) == [
        ("back propagation", "explained", "tutor", None, None)
    ]


@pytest.fixture
def rendezvous() -> _Rendezvous:
    return _Rendezvous()


class TestConcurrency:
    @pytest.fixture
    def extra_tools(self, rendezvous: _Rendezvous) -> Sequence[Tool]:
        return (rendezvous.tool("left", "right"), rendezvous.tool("right", "left"))

    async def test_tools_in_one_response_run_concurrently(
        self, client: httpx.AsyncClient, model: ScriptedModelClient
    ) -> None:
        model.script(
            ScriptedReply("", tool_calls=[ToolCall("left", {}), ToolCall("right", {})]),
            ScriptedReply("Both done."),
        )

        events = parse_sse(await send(client, await new_conversation(client), "Go"))

        results = [d for n, d in events if n == "tool_result"]
        assert sorted(r["content"]["done"] for r in results) == ["left", "right"]
        assert all(r["is_error"] is False for r in results)


class TestToolErrors:
    @pytest.fixture
    def extra_tools(self) -> Sequence[Tool]:
        return (_Boom(),)  # type: ignore[list-item]

    async def test_a_raising_tool_and_invalid_input_return_is_error_and_loop_goes_on(
        self, client: httpx.AsyncClient, model: ScriptedModelClient
    ) -> None:
        model.script(
            ScriptedReply(
                "",
                tool_calls=[
                    ToolCall("boom", {}),
                    ToolCall("mark_explained", {"concept": 42}),
                    ToolCall("mark_explained", {}),
                    ToolCall("no_such_tool", {}),
                ],
            ),
            ScriptedReply("Recovered."),
        )
        conversation = await new_conversation(client)

        events = parse_sse(await send(client, conversation, "Go"))

        results = [d for n, d in events if n == "tool_result"]
        assert len(results) == 4
        assert all(r["is_error"] is True for r in results)
        assert "secret internals" not in str(events)
        assert events[-1] == ("turn_end", {"run_id": None, "stop_reason": "end_turn"})
        assert len(model.requests) == 2

        # Invalid input never ran: no Concept (not even one called "42") was
        # introduced, so the next turn still has no context message to send.
        model.script(ScriptedReply("Next."))
        next_turn = parse_sse(await send(client, conversation, "And now?"))
        assert "context_message" not in [n for n, _ in next_turn]
        assert all(m["role"] != "system" for m in await stored(client, conversation))


# ---------------------------------------------------------------------------
# max_tokens and refusal
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("stop_reason", ["max_tokens", "refusal"])
async def test_max_tokens_and_refusal_end_the_turn_with_a_notice_and_run_no_tool(
    client: httpx.AsyncClient, model: ScriptedModelClient, stop_reason: str
) -> None:
    model.script(
        ScriptedReply("Partial", stop_reason=stop_reason, tool_calls=explain("X"))
    )
    conversation = await new_conversation(client)

    events = parse_sse(await send(client, conversation, "Go"))

    names = [n for n, _ in events]
    assert "tool_result" not in names
    notices = [d for n, d in events if n == "notice"]
    assert [n["kind"] for n in notices] == [stop_reason]
    assert notices[0]["message"]
    assert events[-1] == ("turn_end", {"run_id": None, "stop_reason": stop_reason})
    messages = await stored(client, conversation)
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["request"]["stop_reason"] == stop_reason
    assert len(model.requests) == 1


# ---------------------------------------------------------------------------
# The tool-round cap
# ---------------------------------------------------------------------------
class TestToolRoundCap:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"tutor_max_tool_rounds": 2})

    async def test_cap_ends_the_turn_with_a_notice_after_the_last_results(
        self, client: httpx.AsyncClient, model: ScriptedModelClient
    ) -> None:
        model.script(
            ScriptedReply("", tool_calls=explain("A")),
            ScriptedReply("", tool_calls=explain("B")),
            ScriptedReply("never sent"),
        )
        conversation = await new_conversation(client)

        events = parse_sse(await send(client, conversation, "Go"))

        assert [d["kind"] for n, d in events if n == "notice"] == ["tool_round_cap"]
        assert events[-1][0] == "turn_end"
        assert len(model.requests) == 2
        messages = await stored(client, conversation)
        assert [m["role"] for m in messages] == [
            "user",
            "assistant",
            "user",
            "assistant",
            "user",
        ]
        assert messages[-1]["content"][0]["type"] == "tool_result"


def test_tutor_tool_round_cap_defaults_to_15() -> None:
    assert Settings(_env_file=None).tutor_max_tool_rounds == 15  # pyright: ignore[reportCallIssue]


# ---------------------------------------------------------------------------
# Trace events
# ---------------------------------------------------------------------------
async def test_thinking_summaries_stream_for_each_response(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("", thinking="Mark it.", tool_calls=explain("A")),
        ScriptedReply("Done.", thinking="Wrap up."),
    )

    events = parse_sse(await send(client, await new_conversation(client), "Go"))

    assert [d["text"] for n, d in events if n == "thinking_summary"] == [
        "Mark it.",
        "Wrap up.",
    ]
