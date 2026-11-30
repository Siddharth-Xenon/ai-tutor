"""Tail repair: answer tool calls an interruption left without results.

Before any run starts, each ``tool_use`` in the last assistant message that
has no result gets an ``is_error`` result saying it was interrupted. Tools
are never re-run automatically; the agent is told and decides. One rule
covers Stop, disconnect, crash and ``max_tokens``.

Callers that hold some calls open on purpose (a pending Quiz) pass their ids
in ``exempt``.
"""

from collections.abc import Collection, Sequence
from typing import cast

from app.core.ports import ApiMessage, ContentBlock

INTERRUPTED = (
    "This tool call was interrupted before it returned a result. It was not re-run."
)


def tail_repair(
    history: Sequence[ApiMessage], exempt: Collection[str] = ()
) -> list[ContentBlock]:
    """Return the ``tool_result`` blocks to store after the last assistant
    message, or an empty list when nothing is unanswered."""
    last_assistant = next(
        (
            i
            for i in range(len(history) - 1, -1, -1)
            if history[i]["role"] == "assistant"
        ),
        None,
    )
    if last_assistant is None:
        return []
    answered: set[str] = {
        str(block["tool_use_id"])
        for message in history[last_assistant + 1 :]
        if message["role"] == "user"
        for block in _blocks(message)
        if block.get("type") == "tool_result"
    }
    return [
        {
            "type": "tool_result",
            "tool_use_id": block["id"],
            "content": INTERRUPTED,
            "is_error": True,
        }
        for block in _blocks(history[last_assistant])
        if block.get("type") == "tool_use"
        and block["id"] not in answered
        and block["id"] not in exempt
    ]


def _blocks(message: ApiMessage) -> list[ContentBlock]:
    """A message's content blocks; plain-string content has none."""
    content = message["content"]
    return cast(list[ContentBlock], content) if isinstance(content, list) else []
