"""The pending Quiz's egress schemas drop the answer key by their shape, so an
unredacted Quiz reaching them still leaves the server without it."""

import json
from typing import Any

from app.api.sse import encode
from app.schemas.conversation import PendingQuizOut
from app.services.tutor.quiz import QuizPendingEvent

UNREDACTED: dict[str, Any] = {
    "concept": "Chain rule",
    "questions": [
        {
            "prompt": "d/dx sin(2x)?",
            "options": ["2cos(2x)", "cos(2x)"],
            "correct_index": 0,
        },
        {
            "prompt": "Why?",
            "options": ["Outer times inner", "Sum rule"],
            "correct_index": 0,
            "allow_free_text": True,
            "reference_answer": "Multiply the outer derivative by the inner one.",
        },
    ],
}

QUESTIONS = [
    {
        "prompt": "d/dx sin(2x)?",
        "options": ["2cos(2x)", "cos(2x)"],
        "allow_free_text": False,
    },
    {
        "prompt": "Why?",
        "options": ["Outer times inner", "Sum rule"],
        "allow_free_text": True,
    },
]


def test_pending_quiz_out_has_no_answer_key() -> None:
    out = PendingQuizOut.model_validate({"tool_use_id": "toolu_1", "quiz": UNREDACTED})

    assert out.model_dump(mode="json") == {
        "tool_use_id": "toolu_1",
        "quiz": {"concept": "Chain rule", "questions": QUESTIONS},
    }


def test_quiz_pending_event_has_no_answer_key() -> None:
    frame = encode(QuizPendingEvent("toolu_1", UNREDACTED))

    data = json.loads(frame.split("data: ", 1)[1])
    assert data == {
        "run_id": None,
        "tool_use_id": "toolu_1",
        "quiz": {"concept": "Chain rule", "questions": QUESTIONS},
    }
