"""Quiz grading: answer-key grading, Mastery writes and the resume message.

The Tutor writes the Quiz, answer key included; the app grades it (ADR-0006).
An option answer is compared with the answer key, with no model call; a
free-text answer gets a Grader verdict (``None`` when the Grader failed,
which leaves it ``graded: false`` with no Learning Event). Grading, the
Learning Events, the resume message and clearing the pending Quiz happen in
the caller's one Unit of Work.
"""

import json
from dataclasses import dataclass
from typing import Any, Self

from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import InvalidQuizAnswerError
from app.core.ports import ContentBlock
from app.models.concept import Mastery
from app.models.quiz import PendingQuiz
from app.repositories.concepts import ConceptRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.quizzes import PendingQuizRepository
from app.services.learning.concepts import concept_key, display_name
from app.services.learning.grader import GradeVerdict, grading_brief
from app.services.learning.mastery import MasteryState, apply_event

type QuizAnswer = int | str
"""An option index, or a free-text answer."""

UNGRADED = "Couldn't grade this answer"


@dataclass(frozen=True, slots=True)
class QuestionResult:
    """How one answered question went, as the Tutor reads it in the Quiz
    result. ``evidence`` is set only when the Grader graded the answer."""

    answer: str
    graded: bool
    correct: bool | None
    misconception: str | None
    feedback: str
    mastery: Mastery
    evidence: list[dict[str, Any]] | None = None

    def to_json(self) -> dict[str, Any]:
        """The JSON object stored in the resume message; ``evidence`` only
        when set."""
        out: dict[str, Any] = {
            "answer": self.answer,
            "graded": self.graded,
            "correct": self.correct,
            "misconception": self.misconception,
            "feedback": self.feedback,
        }
        if self.evidence is not None:
            out["evidence"] = self.evidence
        out["mastery"] = self.mastery
        return out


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


def free_text_briefs(quiz: AskQuizInput, answers: list[QuizAnswer]) -> dict[int, str]:
    """The Grader brief for each free-text answer, by question index."""
    return {
        i: grading_brief(quiz.concept, q.prompt, q.reference_answer or "", a)
        for i, (q, a) in enumerate(zip(quiz.questions, answers, strict=True))
        if isinstance(a, str)
    }


def check_answers(quiz: AskQuizInput, answers: list[QuizAnswer]) -> None:
    """Raise ``InvalidQuizAnswerError`` when the answers don't fit the Quiz."""
    if len(answers) != len(quiz.questions):
        raise InvalidQuizAnswerError(
            f"Expected {len(quiz.questions)} answers, got {len(answers)}."
        )
    for number, (question, answer) in enumerate(
        zip(quiz.questions, answers, strict=True), start=1
    ):
        if isinstance(answer, str):
            if not question.allow_free_text:
                raise InvalidQuizAnswerError(
                    f"Question {number} does not take a free-text answer."
                )
        elif not 0 <= answer < len(question.options):
            raise InvalidQuizAnswerError(f"Question {number} has no option {answer}.")


async def record_answer(
    repository: ConceptRepository,
    name: str,
    *,
    correct: bool,
    origin: str,
    tool_use_id: str,
) -> Mastery:
    """Write one ``answer`` Learning Event inside the caller's Unit of Work,
    apply the state machine, and return the Concept's new Mastery."""
    key = concept_key(name)
    if not key:
        raise ValueError("A Concept name must not be blank")
    concept = await repository.get_or_add(key, display_name(name))
    await repository.add_event(
        key, kind="answer", origin=origin, correct=correct, tool_use_id=tool_use_id
    )
    after = apply_event(
        MasteryState(concept.mastery, concept.streak),
        "correct" if correct else "wrong",
    )
    concept.mastery, concept.streak = after.mastery, after.streak
    return after.mastery


async def resolve_quiz(
    session: AsyncSession,
    pending: PendingQuiz,
    answers: list[QuizAnswer] | None,
    verdicts: dict[int, GradeVerdict | None] | None = None,
) -> dict[str, Any]:
    """Grade the answers (``None`` = skipped) with the Grader ``verdicts`` for
    the free-text ones, store the resume message and clear the pending Quiz,
    all in the caller's Unit of Work. Returns the Quiz result the Tutor gets.

    Raises ``InvalidQuizAnswerError`` before writing anything when the
    answers don't fit the Quiz.
    """
    quiz = AskQuizInput.model_validate(pending.quiz)
    if answers is None:
        result: dict[str, Any] = {"skipped": True}
    else:
        check_answers(quiz, answers)
        concepts = ConceptRepository(session)
        graded: list[QuestionResult] = []
        for index, (question, answer) in enumerate(
            zip(quiz.questions, answers, strict=True)
        ):
            if isinstance(answer, str):
                verdict = (verdicts or {}).get(index)
                graded.append(
                    await _free_text(concepts, quiz, pending, answer, verdict)
                )
                continue
            correct = answer == question.correct_index
            mastery = await record_answer(
                concepts,
                quiz.concept,
                correct=correct,
                origin="answer_key",
                tool_use_id=pending.tool_use_id,
            )
            graded.append(
                QuestionResult(
                    answer=question.options[answer],
                    graded=True,
                    correct=correct,
                    misconception=None,
                    feedback=_feedback(question, correct),
                    mastery=mastery,
                )
            )
        result = {"questions": [g.to_json() for g in graded]}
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


async def _free_text(
    concepts: ConceptRepository,
    quiz: AskQuizInput,
    pending: PendingQuiz,
    answer: str,
    verdict: GradeVerdict | None,
) -> QuestionResult:
    if verdict is None:
        concept = await concepts.get(concept_key(quiz.concept))
        return QuestionResult(
            answer=answer,
            graded=False,
            correct=None,
            misconception=None,
            feedback=UNGRADED,
            mastery=concept.mastery if concept else "unseen",
        )
    mastery = await record_answer(
        concepts,
        quiz.concept,
        correct=verdict.correct,
        origin="grader",
        tool_use_id=pending.tool_use_id,
    )
    return QuestionResult(
        answer=answer,
        graded=True,
        correct=verdict.correct,
        misconception=verdict.misconception,
        feedback=verdict.feedback,
        mastery=mastery,
        evidence=[e.model_dump() for e in verdict.evidence],
    )


def _feedback(question: QuizQuestion, correct: bool) -> str:
    if correct:
        return "Correct: the User chose the answer-key option."
    expected = question.options[question.correct_index]
    return f"Incorrect: the answer-key option is {expected!r}."
