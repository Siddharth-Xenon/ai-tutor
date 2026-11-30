"""Seam 1: one Visual per reply, and a failed Visual never breaks the reply."""

import asyncio

import httpx
import pytest

from tests.api.conftest import parse_sse, send
from tests.api.test_quiz import quiz
from tests.api.test_visualizer import (
    API,
    converse,
    result_for,
    submit_visual,
    visualize,
)
from tests.fakes.model import ScriptedModelClient, ScriptedReply


def visualize_results(body: str) -> list[dict[str, object]]:
    """The streamed results of the Tutor's ``visualize`` calls, in call order."""
    events = parse_sse(body)
    ids = [d["id"] for n, d in events if n == "tool_call" and d["name"] == "visualize"]
    results = {d["tool_use_id"]: d for n, d in events if n == "tool_result"}
    return [results[i] for i in ids]


async def test_a_second_visualize_in_the_same_response_starts_no_run(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply(
            "Two views.",
            tool_calls=[
                visualize(idea="Range peaks at 45 degrees."),
                visualize(idea="Height grows with speed."),
            ],
        ),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("Try the slider."),
    )

    cid, body = await converse(client, "Show me projectile motion")

    first, second = visualize_results(body)
    assert first["is_error"] is False
    assert second["is_error"] is True
    assert "one visualize" in str(second["content"]).lower()
    assert [n for n, _ in parse_sse(body)].count("subagent_start") == 1
    detail = (await client.get(f"{API}/{cid}")).json()
    assert [r["status"] for r in detail["agent_runs"]] == ["completed"]
    assert len(detail["visuals"]) == 1


async def test_a_second_visualize_in_a_later_round_starts_no_run(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("And one more.", tool_calls=[visualize(idea="Drag matters.")]),
        ScriptedReply("Try the slider."),
    )

    cid, body = await converse(client, "Show me projectile motion")

    first, second = visualize_results(body)
    assert first["is_error"] is False
    assert second["is_error"] is True
    assert result_for(model, str(second["tool_use_id"]))["is_error"] is True
    assert [n for n, _ in parse_sse(body)].count("subagent_start") == 1
    detail = (await client.get(f"{API}/{cid}")).json()
    assert [r["status"] for r in detail["agent_runs"]] == ["completed"]


async def test_a_second_visualize_after_a_quiz_answer_starts_no_run(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    # The resume after a Quiz answer continues the same reply.
    model.script(
        ScriptedReply("Look.", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("Check yourself.", tool_calls=[quiz()]),
    )
    cid, body = await converse(client, "Show me projectile motion")
    quiz_id = parse_sse(body)[-1][1]["tool_use_id"]
    model.script(
        ScriptedReply("One more.", tool_calls=[visualize(idea="Drag matters.")]),
        ScriptedReply("Try the slider."),
    )

    response = await client.post(
        f"{API}/{cid}/quiz",
        json={"tool_use_id": quiz_id, "answers": [{"option": 0}]},
    )

    (second,) = visualize_results(response.text)
    assert second["is_error"] is True
    assert "one visualize" in str(second["content"]).lower()
    assert "subagent_start" not in [n for n, _ in parse_sse(response.text)]
    detail = (await client.get(f"{API}/{cid}")).json()
    assert [r["status"] for r in detail["agent_runs"]] == ["completed"]
    assert len(detail["visuals"]) == 1


async def test_a_second_visualize_after_a_retry_starts_no_run(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    # Retry continues the unfinished reply, which already made its Visual.
    model.script(
        ScriptedReply("Look.", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("", error=RuntimeError("down")),
    )
    cid, _ = await converse(client, "Show me projectile motion")
    model.script(
        ScriptedReply("Again.", tool_calls=[visualize(idea="Drag matters.")]),
        ScriptedReply("Try the slider."),
    )

    response = await client.post(f"{API}/{cid}/retry")

    (second,) = visualize_results(response.text)
    assert second["is_error"] is True
    assert "one visualize" in str(second["content"]).lower()
    detail = (await client.get(f"{API}/{cid}")).json()
    assert [r["status"] for r in detail["agent_runs"]] == ["completed"]


async def test_the_next_reply_may_visualize_again(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("Try the slider."),
    )
    cid, _ = await converse(client, "Show me projectile motion")
    model.script(
        ScriptedReply("", tool_calls=[visualize(idea="Speed sets the range.")]),
        ScriptedReply("", tool_calls=[submit_visual(title="Speed and range")]),
        ScriptedReply("Now raise the speed."),
    )

    body = await send(client, cid, "And the speed?")

    (result,) = visualize_results(body)
    assert result["is_error"] is False
    detail = (await client.get(f"{API}/{cid}")).json()
    assert [r["status"] for r in detail["agent_runs"]] == ["completed", "completed"]


@pytest.mark.parametrize(
    ("replies", "status"),
    [
        ([ScriptedReply("", error=RuntimeError("boom"))], "failed"),
        ([ScriptedReply("No.", stop_reason="refusal")], "refused"),
        ([ScriptedReply("Here is the idea in words.")], "failed"),
        (
            [ScriptedReply("", tool_calls=[submit_visual(title="")]) for _ in range(8)],
            "capped",
        ),
    ],
    ids=["error", "refusal", "no-submit", "cap"],
)
async def test_a_visualizer_that_does_not_finish_becomes_an_error_result(
    client: httpx.AsyncClient,
    model: ScriptedModelClient,
    replies: list[ScriptedReply],
    status: str,
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[visualize()]),
        *replies,
        ScriptedReply("Picture the angle rising instead."),
    )

    cid, body = await converse(client, "Show me projectile range")

    (streamed,) = visualize_results(body)
    assert streamed["is_error"] is True
    result = result_for(model, str(streamed["tool_use_id"]))
    assert result["is_error"] is True
    message = result["content"][0]["text"]
    assert status in message
    assert "Continue without a Visual" in message
    events = parse_sse(body)
    assert events[-1][0] == "turn_end"  # the reply goes on in words
    detail = (await client.get(f"{API}/{cid}")).json()
    assert [r["status"] for r in detail["agent_runs"]] == [status]
    assert detail["visuals"] == []
    assert detail["messages"][-1]["content"][-1]["text"] == (
        "Picture the angle rising instead."
    )


async def test_stop_during_a_visualizer_run_stores_it_cancelled_with_no_visual(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    started = asyncio.Event()
    model.script(
        ScriptedReply("Let me show you.", tool_calls=[visualize()]),
        ScriptedReply("Drawing the slider", hold=started),
    )
    cid = (await client.post(API)).json()["id"]

    request = asyncio.create_task(send(client, cid, "Show me projectile range"))
    await asyncio.wait_for(started.wait(), timeout=2)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request

    detail = (await client.get(f"{API}/{cid}")).json()
    assert [r["status"] for r in detail["agent_runs"]] == ["cancelled"]
    assert detail["visuals"] == []


async def test_the_tutor_prompt_says_when_to_visualize(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("Plain words."))

    await converse(client, "Hi")

    rule = next(
        line for line in model.requests[0].system.splitlines() if "`visualize`" in line
    )
    for phrase in ("parameter-driven", "at most one", "title and caption", "controls"):
        assert phrase in rule
