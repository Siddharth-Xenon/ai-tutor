"""Seam 1: usage, timings and cost stream per request and sum per agent run."""

from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import ModelPrice, Settings
from tests.api.conftest import parse_sse, send
from tests.api.test_grader import answer_text, free_text_quiz, verdict
from tests.fakes.model import ScriptedModelClient, ScriptedReply

API = "/api/v1/conversations"

QUIZ_USAGE = {
    "input_tokens": 1000,
    "output_tokens": 200,
    "cache_read_input_tokens": 4000,
    "cache_creation_input_tokens": 500,
}
GRADER_USAGE = {
    "input_tokens": 300,
    "output_tokens": 50,
    "cache_read_input_tokens": 0,
    "cache_creation_input_tokens": 100,
}
FINAL_USAGE = {
    "input_tokens": 100,
    "output_tokens": 400,
    "cache_read_input_tokens": 5000,
    "cache_creation_input_tokens": 0,
}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    price = ModelPrice(input=1.0, output=10.0, cache_read=0.1, cache_write=2.0)
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        tutor_model="tutor-x",
        grader_model="grader-x",
        prices={"tutor-x": price, "grader-x": price},
    )


def usage_events(body: str) -> list[dict[str, Any]]:
    return [data for name, data in parse_sse(body) if name == "usage"]


async def test_usage_streams_per_request_and_sums_per_run_after_reload(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    quiz = ScriptedReply("Quiz time.", tool_calls=[free_text_quiz()], usage=QUIZ_USAGE)
    grade = verdict(correct=True)
    grade.usage = GRADER_USAGE
    model.script(quiz, grade, ScriptedReply("Well done.", usage=FINAL_USAGE))
    cid = (await client.post(API)).json()["id"]

    paused = usage_events(await send(client, cid, "Teach me backprop"))
    detail = (await client.get(f"{API}/{cid}")).json()
    tool_use_id = detail["pending_quiz"]["tool_use_id"]
    answered = usage_events((await answer_text(client, cid, tool_use_id, "x")).text)

    # Costs worked by hand: $1/$10/$0.10/$2 per million tokens.
    assert [(e["run_id"], e["usage"], e["cost_usd"]) for e in paused] == [
        (None, QUIZ_USAGE, pytest.approx(0.0044))
    ]
    detail = (await client.get(f"{API}/{cid}")).json()
    (run,) = detail["agent_runs"]
    assert [(e["run_id"], e["usage"], e["cost_usd"]) for e in answered] == [
        (run["id"], GRADER_USAGE, pytest.approx(0.001)),
        (None, FINAL_USAGE, pytest.approx(0.0046)),
    ]
    assert all(e["model"] in ("tutor-x", "grader-x") for e in paused + answered)

    # The run's totals sum its requests; nothing streamed is lost on reload.
    totals = run["totals"]
    assert {k: totals[k] for k in GRADER_USAGE} == GRADER_USAGE
    assert totals["cost_usd"] == pytest.approx(0.001)
    assert totals["requests"] == 1
    streamed = [
        (e["time_to_first_token_ms"], e["total_ms"], e["usage"])
        for e in paused + answered
    ]
    stored_tutor = [m["request"] for m in detail["messages"] if m["request"]]
    stored = [
        (r["time_to_first_token_ms"], r["total_ms"], r["usage"])
        for r in [stored_tutor[0], *run["requests"], stored_tutor[1]]
    ]
    assert stored == streamed
    assert (
        totals["time_to_first_token_ms"] == run["requests"][0]["time_to_first_token_ms"]
    )
    assert totals["total_ms"] == sum(r["total_ms"] for r in run["requests"])


def usage_of(totals: dict[str, Any]) -> dict[str, int]:
    return {k: totals[k] for k in QUIZ_USAGE}


async def test_each_reply_sums_the_tutors_requests_and_its_nested_runs(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    quiz = ScriptedReply("Quiz time.", tool_calls=[free_text_quiz()], usage=QUIZ_USAGE)
    grade = verdict(correct=True)
    grade.usage = GRADER_USAGE
    model.script(quiz, grade, ScriptedReply("Well done.", usage=FINAL_USAGE))
    cid = (await client.post(API)).json()["id"]
    await send(client, cid, "Teach me backprop")
    pending = (await client.get(f"{API}/{cid}")).json()["pending_quiz"]
    await answer_text(client, cid, pending["tool_use_id"], "x")

    detail = (await client.get(f"{API}/{cid}")).json()
    asked, answered = detail["replies"]
    (grader,) = detail["agent_runs"]
    tutor_requests = [m["request"] for m in detail["messages"] if m["request"]]

    # The reply that asked: the Tutor's one request, nothing nested.
    assert usage_of(asked["tutor"]) == QUIZ_USAGE
    assert asked["totals"] == asked["tutor"]
    assert asked["tutor"]["cost_usd"] == pytest.approx(0.0044)
    # The reply after the answer: the Grader run, then the Tutor's request.
    assert answered["runs"] == [grader["id"]]
    assert usage_of(answered["tutor"]) == FINAL_USAGE
    assert answered["tutor"]["requests"] == 1
    assert usage_of(answered["totals"]) == {
        "input_tokens": 400,
        "output_tokens": 450,
        "cache_read_input_tokens": 5000,
        "cache_creation_input_tokens": 100,
    }
    assert answered["totals"]["requests"] == 2
    assert answered["totals"]["cost_usd"] == pytest.approx(0.0056)
    # Time to first token is the reply's first request: the Grader's.
    grader_first = grader["requests"][0]["time_to_first_token_ms"]
    assert answered["totals"]["time_to_first_token_ms"] == grader_first
    assert (
        answered["tutor"]["time_to_first_token_ms"]
        == tutor_requests[-1]["time_to_first_token_ms"]
    )
