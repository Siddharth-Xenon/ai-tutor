"""Egress shapes for a pending Quiz: never its answer key.

The fields are the whole of what the browser may see. Anything else in the
stored ``ask_quiz`` input, ``correct_index`` and ``reference_answer`` above
all, is dropped on validation, so the shape enforces it even if redaction is
skipped upstream.
"""

from pydantic import BaseModel, ConfigDict


class QuizQuestionOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    prompt: str
    options: list[str]
    allow_free_text: bool = False


class QuizOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    concept: str
    questions: list[QuizQuestionOut]


class PendingQuizOut(BaseModel):
    """The Quiz waiting for an answer, without its answer key.

    The one pending-Quiz shape: a Conversation's ``pending_quiz`` and the
    ``quiz_pending`` event (which adds its ``run_id``) both use it.
    """

    model_config = ConfigDict(from_attributes=True)

    tool_use_id: str
    quiz: QuizOut
