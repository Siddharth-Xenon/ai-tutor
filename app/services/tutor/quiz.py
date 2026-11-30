"""The Quiz tool: ``ask_quiz`` and its redaction while pending.

The Tutor writes the Quiz, answer key included; the app grades it in
``app.services.learning.quiz`` (ADR-0006). The answer key never leaves the
server while the Quiz is pending.
"""

from dataclasses import dataclass
from typing import Any, ClassVar, cast

from pydantic import BaseModel

from app.core.ports import ContentBlock
from app.services.learning.quiz import AskQuizInput

ASK_QUIZ = "ask_quiz"
SECRET_FIELDS = ("correct_index", "reference_answer")
"""Removed from every question while the Quiz is pending."""


class AskQuiz:
    """Never runs: the loop pauses on it (``AgentSpec.pause_tool``)."""

    name = ASK_QUIZ
    description = (
        "Show the User a short Quiz card on one Concept: 1-3 questions, each "
        "with 2-4 options and the index of the correct one. Your reply pauses "
        "until the User answers or skips; the app grades the answers and "
        "returns, per question, the answer, whether it was correct, feedback "
        "and the Concept's new Mastery. Explain from that result; do not "
        "re-grade. At most one ask_quiz per response."
    )
    input_model: ClassVar[type[BaseModel]] = AskQuizInput

    async def run(self, tool_input: Any) -> Any:
        raise RuntimeError("ask_quiz pauses the run; it is never run as a tool")


def redact(quiz: Any) -> Any:
    """The ``ask_quiz`` input without its answer key and reference answers."""
    if not isinstance(quiz, dict):
        return quiz
    data = cast(dict[str, Any], quiz)
    questions = data.get("questions")
    if not isinstance(questions, list):
        return dict(data)
    return {
        **data,
        "questions": [
            {k: v for k, v in cast(dict[str, Any], q).items() if k not in SECRET_FIELDS}
            if isinstance(q, dict)
            else q
            for q in cast(list[Any], questions)
        ],
    }


def redact_messages(
    contents: list[list[ContentBlock]], tool_use_id: str
) -> list[list[ContentBlock]]:
    """Message contents with the pending Quiz's ``tool_use`` redacted."""
    return [
        [
            {**b, "input": redact(b.get("input"))}
            if b.get("type") == "tool_use" and b.get("id") == tool_use_id
            else b
            for b in content
        ]
        for content in contents
    ]


@dataclass(frozen=True, slots=True)
class QuizPendingEvent:
    """The run paused on a Quiz. ``quiz`` is already redacted."""

    tool_use_id: str
    quiz: Any
    run_id: str | None = None
    name: str = "quiz_pending"
