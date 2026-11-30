"""Seam 1: free-text Quiz answers graded by an app-started Grader Subagent."""

import asyncio
import json
import sqlite3
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from tests.api.conftest import parse_sse, send
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall

API = "/api/v1/conversations"
REFERENCE = "Gradients flow backwards through the chain rule."


def free_text_quiz(n: int = 1) -> ToolCall:
    questions = [
        {
            "prompt": f"Why does backprop work ({i})?",
            "options": ["Chain rule", "Bayes rule"],
            "correct_index": 0,
            "allow_free_text": True,
            "reference_answer": REFERENCE,
        }
        for i in range(n)
    ]
    return ToolCall("ask_quiz", {"concept": "Backpropagation", "questions": questions})


def verdict(correct: bool = True, misconception: str | None = None) -> ScriptedReply:
    return ScriptedReply(
        "",
        tool_calls=[
            ToolCall(
                "submit_grade",
                {
                    "correct": correct,
                    "misconception": misconception,
                    "feedback": "Right idea." if correct else "Not quite.",
                    "evidence": [],
                },
            )
        ],
    )


async def pause(
    client: httpx.AsyncClient, model: ScriptedModelClient, n: int = 1
) -> tuple[str, str]:
    model.script(ScriptedReply("Quiz time.", tool_calls=[free_text_quiz(n)]))
    cid = (await client.post(API)).json()["id"]
    events = parse_sse(await send(client, cid, "Teach me backprop"))
    assert events[-1][0] == "quiz_pending"
    return cid, events[-1][1]["tool_use_id"]


async def answer_text(
    client: httpx.AsyncClient, cid: str, tool_use_id: str, *texts: str
) -> httpx.Response:
    return await client.post(
        f"{API}/{cid}/quiz",
        json={"tool_use_id": tool_use_id, "answers": [{"text": t} for t in texts]},
    )


def quiz_result(model: ScriptedModelClient, tool_use_id: str) -> dict[str, Any]:
    blocks = model.requests[-1].messages[-1]["content"]
    block = next(b for b in blocks if b.get("tool_use_id") == tool_use_id)
    return json.loads(block["content"][0]["text"])


async def test_free_text_answer_is_graded_by_an_isolated_grader(
    client: httpx.AsyncClient, model: ScriptedModelClient, settings: Settings
) -> None:
    cid, tool_use_id = await pause(client, model)
    model.script(verdict(correct=True), ScriptedReply("Well done."))

    response = await answer_text(client, cid, tool_use_id, "It applies the chain rule")

    assert response.status_code == 200
    grader_request = model.requests[1]
    # Isolation: a fresh context holding only the brief built by code.
    assert len(grader_request.messages) == 1
    brief = grader_request.messages[0]["content"][0]["text"]
    for part in (
        "Backpropagation",
        "Why does backprop work (0)?",
        REFERENCE,
        "It applies the chain rule",
    ):
        assert part in brief
    assert "Teach me backprop" not in json.dumps(grader_request.messages)
    assert [t["name"] for t in grader_request.tools] == ["submit_grade"]
    assert grader_request.tool_choice == {"type": "tool", "name": "submit_grade"}
    assert grader_request.model == settings.grader_model
    assert grader_request.effort == settings.grader_effort

    result = quiz_result(model, tool_use_id)["questions"][0]
    assert result["graded"] is True
    assert result["correct"] is True
    assert result["feedback"] == "Right idea."
    assert result["evidence"] == []
    assert result["mastery"] == "practicing"
    # No API lists Learning Events yet, so read the one row directly.
    db = settings.database_url.removeprefix("sqlite+aiosqlite:///")
    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "SELECT kind, origin, correct, tool_use_id FROM learning_events"
        ).fetchall()
    assert rows == [("answer", "grader", 1, tool_use_id)]

    # Nested events: everything between start and end carries the run's id.
    events = parse_sse(response.text)
    names = [n for n, _ in events]
    start = names.index("subagent_start")
    end = names.index("subagent_end")
    run_id = events[start][1]["run_id"]
    assert run_id
    assert events[start][1]["parent_tool_use_id"] == tool_use_id
    assert events[start][1]["agent"] == "grader"
    assert events[end][1]["status"] == "completed"
    assert all(d["run_id"] == run_id for _, d in events[start : end + 1])
    assert "tool_call" in names[start:end]
    assert all(d["run_id"] is None for _, d in events[end + 1 :])


async def test_agent_run_is_stored_and_returned_on_reload(
    client: httpx.AsyncClient, model: ScriptedModelClient, settings: Settings
) -> None:
    cid, tool_use_id = await pause(client, model)
    model.script(verdict(correct=False, misconception="Thinks it is Bayes"))
    model.script(ScriptedReply("Let's revisit."))
    events = parse_sse((await answer_text(client, cid, tool_use_id, "Bayes")).text)
    run_id = next(d for n, d in events if n == "subagent_start")["run_id"]

    runs = (await client.get(f"{API}/{cid}")).json()["agent_runs"]

    assert len(runs) == 1
    run = runs[0]
    assert run["id"] == run_id
    assert run["parent_tool_use_id"] == tool_use_id
    assert run["agent"] == "grader"
    assert run["model"] == settings.grader_model
    assert run["status"] == "completed"
    assert run["messages"][0]["role"] == "user"
    assert run["messages"][1]["content"][-1]["name"] == "submit_grade"
    assert run["usage"]["output_tokens"] == 300
    assert run["total_ms"] is not None


async def test_two_free_text_answers_get_concurrent_grader_runs(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, tool_use_id = await pause(client, model, n=2)
    model.script(verdict(True), verdict(False, "Mixes up rules"))
    model.script(ScriptedReply("Okay."))

    response = await answer_text(client, cid, tool_use_id, "chain rule", "bayes")

    starts = [d for n, d in parse_sse(response.text) if n == "subagent_start"]
    assert len({s["run_id"] for s in starts}) == 2
    questions = quiz_result(model, tool_use_id)["questions"]
    # The runs race, so either answer may get either scripted verdict.
    assert sorted(q["correct"] for q in questions) == [False, True]
    wrong = next(q for q in questions if not q["correct"])
    assert wrong["misconception"] == "Mixes up rules"
    assert all(q["mastery"] == "practicing" for q in questions)


@pytest.mark.parametrize(
    ("replies", "status"),
    [
        ([ScriptedReply("", error=RuntimeError("boom"))], "failed"),
        ([ScriptedReply("No.", stop_reason="refusal")], "refused"),
        ([ScriptedReply("I think it is right.")], "failed"),
        (
            [
                ScriptedReply("", tool_calls=[ToolCall("submit_grade", {"x": 1})])
                for _ in range(8)
            ],
            "capped",
        ),
    ],
    ids=["error", "refusal", "no-verdict", "cap"],
)
async def test_a_failed_grader_leaves_the_answer_ungraded(
    client: httpx.AsyncClient,
    model: ScriptedModelClient,
    replies: list[ScriptedReply],
    status: str,
) -> None:
    cid, tool_use_id = await pause(client, model)
    model.script(*replies, ScriptedReply("Hmm."))

    response = await answer_text(client, cid, tool_use_id, "chain rule")

    events = parse_sse(response.text)
    end = next(d for n, d in events if n == "subagent_end")
    assert end["status"] == status
    assert events[-1][0] == "turn_end"  # the Tutor still resumes
    result = quiz_result(model, tool_use_id)["questions"][0]
    assert result["graded"] is False
    assert result["feedback"] == "Couldn't grade this answer"
    assert result["mastery"] == "unseen"  # no Learning Event was written
    runs = (await client.get(f"{API}/{cid}")).json()["agent_runs"]
    assert runs[0]["status"] == status


async def test_stop_during_grading_cancels_the_run_and_keeps_the_quiz_pending(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, tool_use_id = await pause(client, model)
    started = asyncio.Event()
    model.script(ScriptedReply("Thinking about it", hold=started))

    request = asyncio.create_task(answer_text(client, cid, tool_use_id, "chain"))
    await asyncio.wait_for(started.wait(), timeout=2)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request

    response = await client.get(f"{API}/{cid}")
    after = response.json()
    assert after["pending_quiz"]["tool_use_id"] == tool_use_id
    assert [r["status"] for r in after["agent_runs"]] == ["cancelled"]
    # The Quiz is asked again, so the reply that asked it did not stop.
    assert [r["notice"] for r in after["replies"]] == [None]
    # The Grader's brief holds the reference answer, which could be submitted.
    assert REFERENCE not in response.text


async def test_free_text_on_an_options_only_question_is_rejected(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply(
            "Quiz.",
            tool_calls=[
                ToolCall(
                    "ask_quiz",
                    {
                        "concept": "Backpropagation",
                        "questions": [
                            {"prompt": "Q?", "options": ["a", "b"], "correct_index": 0}
                        ],
                    },
                )
            ],
        )
    )
    cid = (await client.post(API)).json()["id"]
    tool_use_id = parse_sse(await send(client, cid, "Quiz me"))[-1][1]["tool_use_id"]

    response = await answer_text(client, cid, tool_use_id, "a")

    assert response.status_code == 422
    assert len(model.requests) == 1  # no Grader started
