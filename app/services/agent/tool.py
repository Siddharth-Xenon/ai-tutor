"""Tool interface and registry (Command + Registry), with input validation.

A tool is a command object: a name, a description, a Pydantic input model that
doubles as its JSON schema, and an async ``run``. The registry turns tools
into API definitions and turns ``tool_use`` blocks into ``tool_result``
blocks. Every parsed input is validated before ``run``; a tool that is
unknown, gets invalid input or raises yields an ``is_error`` result instead.
"""

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, ClassVar, Protocol

from pydantic import BaseModel, ValidationError

from app.core.ports import ContentBlock, SpanKind

logger = logging.getLogger(__name__)

TOOL_FAILED = "The tool failed. Do not retry it with the same input."


class Tool(Protocol):
    """One client tool. ``run`` returns a JSON-serializable value or a
    ``BlockResult``.

    A tool may also set ``trace_kind`` (a ``SpanKind``, or ``None``) to say
    how its calls are traced; see ``ToolRegistry.trace_kind``.
    """

    name: str
    description: str
    input_model: ClassVar[type[BaseModel]]

    async def run(self, tool_input: Any) -> Any: ...


class ToolError(Exception):
    """Raised by a tool to fail with a message safe to show the model."""


@dataclass(frozen=True, slots=True)
class BlockResult:
    """A tool result given as content blocks (e.g. ``search_result``) instead
    of JSON. ``trace`` is what the Trace shows for it."""

    blocks: list[ContentBlock]
    trace: Any


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    """The result of one ``tool_use``: the stored block and what the Trace shows."""

    block: ContentBlock
    content: Any
    is_error: bool


class ToolRegistry:
    """Tools by name, in registration order."""

    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"Tool {tool.name!r} is registered twice")
            self._tools[tool.name] = tool

    def definitions(self) -> list[dict[str, Any]]:
        """API tool definitions. ``eager_input_streaming`` streams inputs
        unbuffered, which is why ``execute`` validates every input itself."""
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_model.model_json_schema(),
                "eager_input_streaming": True,
            }
            for tool in self._tools.values()
        ]

    def trace_kind(self, name: str) -> SpanKind | None:
        """The observation type of a call to ``name`` (ADR-0008): ``tool`` by
        default, ``retriever`` for a lookup, or ``None`` for a tool that only
        starts a Subagent, whose ``agent`` observation then stands in its
        place instead of nesting under a duplicate ``tool`` span."""
        tool = self._tools.get(name)
        if tool is None:
            return "tool"
        kind: SpanKind | None = getattr(tool, "trace_kind", "tool")
        return kind

    def validate(self, block: ContentBlock) -> ToolOutcome | None:
        """The ``is_error`` outcome a call would get for an unknown tool or
        invalid input, or ``None`` when it would run."""
        tool = self._tools.get(block["name"])
        if tool is None:
            return _error(block["id"], f"Unknown tool {block['name']!r}.")
        try:
            tool.input_model.model_validate(block.get("input") or {})
        except ValidationError as exc:
            return _error(block["id"], _invalid(exc))
        return None

    async def execute(self, block: ContentBlock) -> ToolOutcome:
        """Run one ``tool_use`` block. Never raises."""
        tool_use_id: str = block["id"]
        tool = self._tools.get(block["name"])
        if tool is None:
            return _error(tool_use_id, f"Unknown tool {block['name']!r}.")
        try:
            parsed = tool.input_model.model_validate(block.get("input") or {})
        except ValidationError as exc:
            return _error(tool_use_id, _invalid(exc))
        try:
            result = await tool.run(parsed)
        except ToolError as exc:
            return _error(tool_use_id, str(exc))
        except Exception:
            logger.exception("Tool %s failed", tool.name)
            return _error(tool_use_id, TOOL_FAILED)
        if isinstance(result, BlockResult):
            return ToolOutcome(
                block={
                    "type": "tool_result",
                    "tool_use_id": tool_use_id,
                    "content": result.blocks,
                },
                content=result.trace,
                is_error=False,
            )
        return ToolOutcome(
            block={
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": [{"type": "text", "text": json.dumps(result)}],
            },
            content=result,
            is_error=False,
        )


def _invalid(exc: ValidationError) -> str:
    # Field paths and messages only: the input itself is not echoed.
    problems = "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'input'}: {e['msg']}"
        for e in exc.errors()
    )
    return f"Invalid input. {problems}"


def error_outcome(tool_use_id: str, message: str) -> ToolOutcome:
    """An ``is_error`` result with a message safe to show."""
    return _error(tool_use_id, message)


def _error(tool_use_id: str, message: str) -> ToolOutcome:
    return ToolOutcome(
        block={
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": [{"type": "text", "text": message}],
            "is_error": True,
        },
        content=message,
        is_error=True,
    )
