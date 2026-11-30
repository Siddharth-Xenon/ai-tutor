"""A tool that answers from a recording instead of running (demo playback)."""

import json
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar

from pydantic import BaseModel

from app.services.agent.recording import Recording, canonical
from app.services.agent.tool import BlockResult, Tool, ToolError

NOT_RECORDED = "This call is not in the recording."


class RecordedTool:
    """Same name, description and input schema as ``tool``; ``run`` returns
    the result stored for the same input, so nothing is searched or recomputed."""

    input_model: ClassVar[type[BaseModel]]

    def __init__(self, tool: Tool, load: Callable[[], Awaitable[Recording]]) -> None:
        self.name = tool.name
        self.description = tool.description
        self.input_model = tool.input_model  # pyright: ignore[reportAttributeAccessIssue]
        self._load = load

    async def run(self, tool_input: Any) -> Any:
        raw = (
            tool_input.model_dump(exclude_unset=True)
            if isinstance(tool_input, BaseModel)
            else tool_input
        )
        recording = await self._load()
        blocks = recording.tool_result(self.name, raw)
        if blocks is None:
            raise ToolError(NOT_RECORDED)
        if (self.name, canonical(raw)) in recording.is_error:
            raise ToolError(blocks[0].get("text", NOT_RECORDED) if blocks else "")
        if len(blocks) == 1 and blocks[0].get("type") == "text":
            text: str = blocks[0].get("text", "")
            try:
                return json.loads(text)
            except ValueError:
                return BlockResult(blocks=blocks, trace=text)
        return BlockResult(blocks=blocks, trace=blocks)
