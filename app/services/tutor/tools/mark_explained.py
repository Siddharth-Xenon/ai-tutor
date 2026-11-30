"""``mark_explained``: the Tutor records that it explained a Concept."""

from typing import Any, ClassVar

from pydantic import BaseModel, Field

from app.services.learning.explained import ExplainedRecorder


class MarkExplainedInput(BaseModel):
    concept: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"\S",
        description="The Concept's name. Reuse an existing name when it fits.",
    )


class MarkExplained:
    name = "mark_explained"
    description = (
        "Record that you just explained a Concept to the User. Call it once per "
        "Concept you explained in this reply. It moves an unseen Concept to "
        "introduced and never changes any other Mastery."
    )
    input_model: ClassVar[type[BaseModel]] = MarkExplainedInput

    def __init__(self, recorder: ExplainedRecorder) -> None:
        self._recorder = recorder

    async def run(self, tool_input: Any) -> Any:
        assert isinstance(tool_input, MarkExplainedInput)
        result = await self._recorder.mark_explained(tool_input.concept)
        return {"concept": result.concept, "mastery": result.mastery}
