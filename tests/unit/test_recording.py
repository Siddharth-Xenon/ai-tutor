"""Demo playback replays each run's own responses, even when runs open the same way."""

from typing import Any

from app.core.ports import ApiMessage, ModelRequest
from app.services.agent.recording import Recording

REQUEST = {
    "model": "deepseek-v4-pro",
    "usage": {"input_tokens": 1, "output_tokens": 1},
    "stop_reason": "end_turn",
}


def user(text: str) -> dict[str, Any]:
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def reply(text: str) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "request": REQUEST,
    }


def calls(tool_use_id: str, query: str) -> dict[str, Any]:
    block: dict[str, Any] = {
        "type": "tool_use",
        "id": tool_use_id,
        "name": "search",
        "input": {},
    }
    return {
        "role": "assistant",
        "content": [{"type": "text", "text": query}, block],
        "request": REQUEST | {"stop_reason": "tool_use"},
    }


def result(tool_use_id: str) -> dict[str, Any]:
    block: dict[str, Any] = {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "content": [],
    }
    return {"role": "user", "content": [block]}


def request(*messages: dict[str, Any]) -> ModelRequest:
    history: list[ApiMessage] = [
        {"role": m["role"], "content": m["content"]} for m in messages
    ]
    return ModelRequest(
        model="deepseek-v4-pro", effort="low", system="", messages=history, max_tokens=1
    )


def text_of(recording: Recording, *messages: dict[str, Any]) -> str:
    return recording.next_response(request(*messages)).content[0]["text"]


def test_conversations_that_open_alike_replay_their_own_later_replies() -> None:
    first = [user("Hi"), reply("Hello!"), user("Teach me backprop"), reply("Backprop")]
    second = [user("Hi"), reply("Hey."), user("Teach me attention"), reply("Attention")]
    recording = Recording.of([first, second])

    later = text_of(recording, user("Hi"), reply("Hello!"), user("Teach me attention"))

    assert later == "Attention"


def test_runs_with_identical_briefs_stay_on_the_run_already_replayed() -> None:
    brief = user("Concept: X\n\nQuestion: Why?")
    first = [brief, calls("toolu_a", "Search A."), result("toolu_a"), reply("A")]
    second = [brief, calls("toolu_b", "Search B."), result("toolu_b"), reply("B")]
    recording = Recording.of([first, second])

    after_b = text_of(
        recording, brief, calls("toolu_b", "Search B."), result("toolu_b")
    )

    assert after_b == "B"
