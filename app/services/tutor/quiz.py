"""The Quiz: ``ask_quiz``, its redaction while pending, and option grading.

The Tutor writes the Quiz, answer key included; the app grades it (ADR-0006).
An option answer is compared with the answer key, with no model call. The
answer key never leaves the server while the Quiz is pending.
"""

import json
from dataclasses import dataclass
from typing import Any, ClassVar, Self, cast

from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import InvalidQuizAnswerError
from app.core.ports import ContentBlock
from app.models.quiz import PendingQuiz
from app.repositories.concepts import ConceptRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.quizzes import PendingQuizRepository
from app.services.learning.mastery import record_answer

ASK_QUIZ = "ask_quiz"
SECRET_FIELDS = ("correct_index", "reference_answer")
"""Removed from every question while the Quiz is pending."""


class QuizQuestion(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    options: list[str] = Field(min_length=2, max_length=4)
    correct_index: int = Field(ge=0, description="Index of the correct option.")
    allow_free_text: bool = False
    reference_answer: str | None = Field(
        default=None,
        max_length=4000,
        description="A model answer. Required when free text is allowed.",
    )

    @model_validator(mode="after")
    def key_fits(self) -> Self:
        if self.correct_index >= len(self.options):
            raise ValueError("correct_index must point at one of the options")
        if self.allow_free_text and not self.reference_answer:
            raise ValueError("reference_answer is required when free text is allowed")
        return self


class AskQuizInput(BaseModel):
    concept: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"\S",
        description="The Concept tested. Reuse an existing name when it fits.",
    )
    questions: list[QuizQuestion] = Field(min_length=1, max_length=3)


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


async def resolve_quiz(
    session: AsyncSession, pending: PendingQuiz, options: list[int] | None
) -> dict[str, Any]:
    """Grade the answers (``None`` = skipped), store the resume message and
    clear the pending Quiz, all in the caller's Unit of Work. Returns the
    Quiz result the Tutor gets.

    Raises ``InvalidQuizAnswerError`` before writing anything when the
    answers don't fit the Quiz.
    """
    quiz = AskQuizInput.model_validate(pending.quiz)
    if options is None:
        result: dict[str, Any] = {"skipped": True}
    else:
        _check(quiz, options)
        concepts = ConceptRepository(session)
        graded: list[dict[str, Any]] = []
        for question, option in zip(quiz.questions, options, strict=True):
            correct = option == question.correct_index
            mastery = await record_answer(
                concepts,
                quiz.concept,
                correct=correct,
                origin="answer_key",
                tool_use_id=pending.tool_use_id,
            )
            graded.append(
                {
                    "answer": question.options[option],
                    "graded": True,
                    "correct": correct,
                    "misconception": None,
                    "feedback": _feedback(question, correct),
                    "mastery": mastery,
                }
            )
        result = {"questions": graded}
    block: ContentBlock = {
        "type": "tool_result",
        "tool_use_id": pending.tool_use_id,
        "content": [{"type": "text", "text": json.dumps(result)}],
    }
    await ConversationRepository(session).add_message(
        pending.conversation_id, "user", [*pending.held_results, block]
    )
    await PendingQuizRepository(session).delete(pending)
    return result


def _check(quiz: AskQuizInput, options: list[int]) -> None:
    if len(options) != len(quiz.questions):
        raise InvalidQuizAnswerError(
            f"Expected {len(quiz.questions)} answers, got {len(options)}."
        )
    for number, (question, option) in enumerate(
        zip(quiz.questions, options, strict=True), start=1
    ):
        if not 0 <= option < len(question.options):
            raise InvalidQuizAnswerError(f"Question {number} has no option {option}.")


def _feedback(question: QuizQuestion, correct: bool) -> str:
    if correct:
        return "Correct: the User chose the answer-key option."
    expected = question.options[question.correct_index]
    return f"Incorrect: the answer-key option is {expected!r}."
