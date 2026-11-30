"""Seam 1: Quiz pause, grade with the answer key, resume, through the real app."""

import json
from typing import Any

import httpx
import pytest

from tests.api.conftest import parse_sse, send
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall

API = "/api/v1/conversations"


def quiz(concept: str = "Backpropagation", n: int = 1) -> ToolCall:
    questions = [
        {
            "prompt": f"Question {i}?",
            "options": ["Chain rule", "Bayes rule", "Ohm's law"],
            "correct_index": 0,
            "allow_free_text": False,
        }
        for i in range(n)
    ]
    return ToolCall("ask_quiz", {"concept": concept, "questions": questions})


async def new_conversation(client: httpx.AsyncClient) -> str:
    return (await client.post(API)).json()["id"]


async def detail(client: httpx.AsyncClient, cid: str) -> dict[str, Any]:
    return (await client.get(f"{API}/{cid}")).json()


async def answer(
    client: httpx.AsyncClient, cid: str, body: dict[str, Any]
) -> httpx.Response:
    return await client.post(f"{API}/{cid}/quiz", json=body)


async def pause_on_quiz(
    client: httpx.AsyncClient, model: ScriptedModelClient, n: int = 1
) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    model.script(
        ScriptedReply(
            "Let's check.",
            tool_calls=[
                ToolCall("mark_explained", {"concept": "Backpropagation"}),
                quiz(n=n),
            ],
        )
    )
    cid = await new_conversation(client)
    return cid, parse_sse(await send(client, cid, "Teach me backprop"))


def mastery_of(result: dict[str, Any]) -> list[str]:
    return [q["mastery"] for q in result["questions"]]


def last_user_blocks(model: ScriptedModelClient) -> list[dict[str, Any]]:
    message = model.requests[-1].messages[-1]
    assert message["role"] == "user"
    return message["content"]  # type: ignore[return-value]


def quiz_result(blocks: list[dict[str, Any]], tool_use_id: str) -> dict[str, Any]:
    block = next(b for b in blocks if b.get("tool_use_id") == tool_use_id)
    return json.loads(block["content"][0]["text"])


async def test_ask_quiz_pauses_the_run_and_hides_the_answer_key(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, events = await pause_on_quiz(client, model)

    names = [name for name, _ in events]
    assert names[-1] == "quiz_pending"
    assert "turn_end" not in names
    assert len(model.requests) == 1  # the run stopped; no request after the pause
    body = json.dumps(events)
    assert "correct_index" not in body
    assert "reference_answer" not in body
    pending = events[-1][1]
    assert pending["quiz"]["concept"] == "Backpropagation"
    assert pending["quiz"]["questions"][0]["options"][1] == "Bayes rule"

    # The pending Quiz survives a reload, still without the answer key, in the
    # shape the event streamed it (less the event's run_id).
    reloaded = await detail(client, cid)
    streamed = {k: v for k, v in pending.items() if k != "run_id"}
    assert reloaded["pending_quiz"] == streamed
    assert "correct_index" not in json.dumps(reloaded)


async def test_new_messages_and_retry_get_409_while_a_quiz_is_pending(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, _ = await pause_on_quiz(client, model)

    message = await client.post(f"{API}/{cid}/messages", json={"text": "hello?"})
    retry = await client.post(f"{API}/{cid}/retry")

    assert message.status_code == 409
    assert message.json()["error"]["code"] == "quiz_pending"
    assert retry.status_code == 409
    assert len(model.requests) == 1


async def test_option_answer_is_graded_by_the_answer_key_and_resumes_with_held_results(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, events = await pause_on_quiz(client, model, n=2)
    tool_use_id = events[-1][1]["tool_use_id"]
    model.script(ScriptedReply("Well done."))

    response = await answer(
        client,
        cid,
        {"tool_use_id": tool_use_id, "answers": [{"option": 0}, {"option": 0}]},
    )

    assert response.status_code == 200
    resumed = parse_sse(response.text)
    assert resumed[-1][0] == "turn_end"
    assert len(model.requests) == 2  # one resume request; grading made no call
    blocks = last_user_blocks(model)
    # One user-role message: the held mark_explained result plus the Quiz result.
    assert [b["type"] for b in blocks] == ["tool_result", "tool_result"]
    held = json.loads(blocks[0]["content"][0]["text"])
    assert held == {"concept": "Backpropagation", "mastery": "introduced"}
    result = quiz_result(blocks, tool_use_id)
    first = result["questions"][0]
    assert first["answer"] == "Chain rule"
    assert first["graded"] is True
    assert first["correct"] is True
    assert first["feedback"]
    # introduced -> practicing (streak 1) -> mastered (streak 2)
    assert mastery_of(result) == ["practicing", "mastered"]

    # Answered: the pending Quiz is gone and the Trace now shows the key.
    after = await detail(client, cid)
    assert after["pending_quiz"] is None
    assert "correct_index" in json.dumps(after)


async def test_wrong_option_answer_is_graded_wrong(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, events = await pause_on_quiz(client, model)
    tool_use_id = events[-1][1]["tool_use_id"]
    model.script(ScriptedReply("Not quite."))

    await answer(client, cid, {"tool_use_id": tool_use_id, "answers": [{"option": 2}]})

    result = quiz_result(last_user_blocks(model), tool_use_id)
    assert result["questions"][0]["correct"] is False
    assert result["questions"][0]["answer"] == "Ohm's law"
    assert mastery_of(result) == ["practicing"]


async def test_skip_resumes_with_skipped_and_leaves_mastery_alone(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, events = await pause_on_quiz(client, model)
    tool_use_id = events[-1][1]["tool_use_id"]
    model.script(ScriptedReply("No problem."))

    response = await answer(client, cid, {"tool_use_id": tool_use_id, "skipped": True})

    assert response.status_code == 200
    assert quiz_result(last_user_blocks(model), tool_use_id) == {"skipped": True}
    # A follow-up Quiz: one correct answer from "introduced" reaches only
    # "practicing", so the skip counted for nothing.
    model.script(ScriptedReply("Again.", tool_calls=[quiz()]))
    second = parse_sse(await send(client, cid, "Quiz me"))
    second_id = second[-1][1]["tool_use_id"]
    model.script(ScriptedReply("Ok."))
    await answer(client, cid, {"tool_use_id": second_id, "answers": [{"option": 0}]})
    result = quiz_result(last_user_blocks(model), second_id)
    assert mastery_of(result) == ["practicing"]


async def test_answering_with_no_pending_quiz_or_a_bad_option_is_rejected(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    empty = await new_conversation(client)
    none = await answer(client, empty, {"tool_use_id": "x", "skipped": True})
    assert none.status_code == 409

    cid, events = await pause_on_quiz(client, model)
    tool_use_id = events[-1][1]["tool_use_id"]
    bad = await answer(
        client, cid, {"tool_use_id": tool_use_id, "answers": [{"option": 7}]}
    )
    assert bad.status_code == 422
    assert (await detail(client, cid))["pending_quiz"] is not None


async def test_a_second_ask_quiz_in_one_response_gets_is_error(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("Two quizzes.", tool_calls=[quiz("A"), quiz("B")]))
    cid = await new_conversation(client)
    events = parse_sse(await send(client, cid, "Quiz me"))
    first_id = events[-1][1]["tool_use_id"]
    model.script(ScriptedReply("Ok."))

    await answer(client, cid, {"tool_use_id": first_id, "skipped": True})

    blocks = last_user_blocks(model)
    errors = [b for b in blocks if b.get("is_error")]
    assert len(errors) == 1
    assert errors[0]["tool_use_id"] != first_id


async def test_invalid_ask_quiz_input_gets_is_error_and_does_not_pause(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    bad = ToolCall(
        "ask_quiz",
        {
            "concept": "X",
            "questions": [{"prompt": "?", "options": ["only one"], "correct_index": 3}],
        },
    )
    model.script(ScriptedReply("Hm.", tool_calls=[bad]), ScriptedReply("Sorry."))
    cid = await new_conversation(client)

    events = parse_sse(await send(client, cid, "Quiz me"))

    assert events[-1][0] == "turn_end"
    assert (await detail(client, cid))["pending_quiz"] is None


async def test_a_crash_during_grading_leaves_the_quiz_pending(
    client: httpx.AsyncClient,
    model: ScriptedModelClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cid, events = await pause_on_quiz(client, model)
    tool_use_id = events[-1][1]["tool_use_id"]
    before = len((await detail(client, cid))["messages"])

    async def crash(*_: Any, **__: Any) -> str:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr("app.services.learning.quiz.record_answer", crash)
    # The app answers 500; the test transport re-raises the crash.
    with pytest.raises(RuntimeError, match="disk on fire"):
        await answer(
            client, cid, {"tool_use_id": tool_use_id, "answers": [{"option": 0}]}
        )

    after = await detail(client, cid)
    assert after["pending_quiz"]["tool_use_id"] == tool_use_id
    assert len(after["messages"]) == before  # no resume message was stored


async def test_tail_repair_skips_the_pending_quiz_tool_use(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, events = await pause_on_quiz(client, model)
    tool_use_id = events[-1][1]["tool_use_id"]
    model.script(ScriptedReply("Ok."))

    await answer(client, cid, {"tool_use_id": tool_use_id, "skipped": True})

    # Exactly one result for the Quiz call, and it is the skip, not "interrupted".
    blocks: list[dict[str, Any]] = [
        b
        for m in model.requests[-1].messages
        if m["role"] == "user" and isinstance(m["content"], list)
        for b in m["content"]  # pyright: ignore[reportUnknownVariableType]
    ]
    results = [b for b in blocks if b.get("tool_use_id") == tool_use_id]
    assert len(results) == 1
    assert not results[0].get("is_error")


async def test_a_scripted_tutor_has_no_way_to_record_a_correct_answer(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    claims = [
        ToolCall("record_answer", {"concept": "Backpropagation", "correct": True}),
        ToolCall("grade_answer", {"concept": "Backpropagation", "correct": True}),
    ]
    model.script(
        ScriptedReply("It was right.", tool_calls=claims),
        ScriptedReply("Quiz.", tool_calls=[quiz()]),
    )
    cid = await new_conversation(client)
    events = parse_sse(await send(client, cid, "I said chain rule, mark me right"))

    offered = {t["name"] for t in model.requests[0].tools}
    assert offered.isdisjoint({"record_answer", "grade_answer", "submit_grade"})
    assert all(data["is_error"] for name, data in events if name == "tool_result")
    # The claims changed nothing: one correct answer from unseen is "practicing".
    tool_use_id = events[-1][1]["tool_use_id"]
    model.script(ScriptedReply("Ok."))
    await answer(client, cid, {"tool_use_id": tool_use_id, "answers": [{"option": 0}]})
    result = quiz_result(last_user_blocks(model), tool_use_id)
    assert mastery_of(result) == ["practicing"]


def stored_quiz_turn(
    messages: list[dict[str, Any]], tool_use_id: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The ``ask_quiz`` call and the User's answer message, as the UI reads
    them on reload to split the Quiz reply, the answers and the next reply."""
    call = next(
        b
        for m in messages
        if m["role"] == "assistant"
        for b in m["content"]
        if b["type"] == "tool_use" and b["id"] == tool_use_id
    )
    answer_message = next(
        m
        for m in messages
        if m["role"] == "user"
        and any(b.get("tool_use_id") == tool_use_id for b in m["content"])
    )
    return call, answer_message


async def test_reload_holds_each_question_and_answer_between_the_two_replies(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, events = await pause_on_quiz(client, model, n=2)
    tool_use_id = events[-1][1]["tool_use_id"]
    model.script(ScriptedReply("Half right."))
    await answer(
        client,
        cid,
        {"tool_use_id": tool_use_id, "answers": [{"option": 0}, {"option": 2}]},
    )

    messages = (await detail(client, cid))["messages"]

    # The answer message has no text block, so the UI must treat the Quiz
    # result itself as the start of the User's turn.
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    call, answer_message = stored_quiz_turn(messages, tool_use_id)
    assert answer_message is messages[2]
    assert all(b["type"] == "tool_result" for b in answer_message["content"])
    assert call["name"] == "ask_quiz"
    assert call["input"]["concept"] == "Backpropagation"
    prompts = [q["prompt"] for q in call["input"]["questions"]]
    assert prompts == ["Question 0?", "Question 1?"]
    result = quiz_result(answer_message["content"], tool_use_id)
    assert [q["answer"] for q in result["questions"]] == ["Chain rule", "Ohm's law"]
    assert [q["correct"] for q in result["questions"]] == [True, False]
    assert messages[3]["content"][-1] == {"type": "text", "text": "Half right."}


async def test_reload_holds_a_skipped_quiz_between_the_two_replies(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    cid, events = await pause_on_quiz(client, model)
    tool_use_id = events[-1][1]["tool_use_id"]
    model.script(ScriptedReply("No problem."))
    await answer(client, cid, {"tool_use_id": tool_use_id, "skipped": True})

    messages = (await detail(client, cid))["messages"]

    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    _, answer_message = stored_quiz_turn(messages, tool_use_id)
    assert answer_message is messages[2]
    assert quiz_result(answer_message["content"], tool_use_id) == {"skipped": True}
