"""The context message: the Tutor's view of the User's state.

It is stored with role ``system`` so the Trace can tell it apart, and sent to
the model as a text block appended to the user turn it follows (the Messages
API has no mid-conversation system role).
"""

from collections.abc import Iterable, Sequence

from app.core.ports import ApiMessage

CONTEXT_ROLE = "system"


def context_snapshot(concepts: Iterable[tuple[str, str]]) -> str | None:
    """Render ``(display name, Mastery)`` pairs, most recently touched first.

    Returns ``None`` when there is nothing to tell the Tutor.
    """
    lines = [f"- {name}: {mastery}" for name, mastery in concepts]
    if not lines:
        return None
    return (
        "<context>\nConcepts the User has met (name: Mastery), most recent first."
        " Reuse these exact names.\n" + "\n".join(lines) + "\n</context>"
    )


def to_api_history(messages: Sequence[ApiMessage]) -> list[ApiMessage]:
    """Stored messages as Messages API turns, folding each context message into
    the user turn before it."""
    history: list[ApiMessage] = []
    for message in messages:
        if message["role"] == CONTEXT_ROLE:
            if history and history[-1]["role"] == "user":
                previous = history[-1]
                history[-1] = {
                    "role": "user",
                    "content": [*previous["content"], *message["content"]],
                }
            else:
                history.append({"role": "user", "content": list(message["content"])})
            continue
        history.append(message)
    return history
