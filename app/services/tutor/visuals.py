"""Visuals: what the Visualizer submits, and the framed page the User sees.

A Visual is model-written HTML, so it only ever renders inside an opaque-origin
``<iframe sandbox="allow-scripts">`` (ADR-0010). The server, not the browser,
wraps the model's markup in the framed document: a CSP that blocks every
network load, then the app's base stylesheet and an error reporter that tells
the parent page when the Visual throws, then the model's markup, which may
override those styles. ``frame_document`` is the one place that wrapper is
built, for the live stream and for stored Conversations alike.
"""

from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from app.core.ports import ApiMessage, ContentBlock
from app.utils.html_syntax import SyntaxIssue, check_html_syntax

VISUALIZER = "visualizer"
"""The Visualizer's AgentSpec name, stored as ``agent_runs.agent``."""

VISUALIZE = "visualize"
"""The Tutor's tool that starts a Visualizer; at most one call per reply."""

SUBMIT_VISUAL = "submit_visual"
"""The Visualizer's final tool: its valid input is the Visual."""

CHECK_VISUAL = "check_visual"
"""The Visualizer's syntax check for a draft, run as often as it likes."""

NO_ERRORS = "No errors."


def describe_issues(issues: Sequence[SyntaxIssue]) -> str:
    """The syntax errors as the Visualizer reads them: one per line, each with
    its place in the page it wrote."""
    if not issues:
        return NO_ERRORS
    return "\n".join(f"Line {i.line}, column {i.column}: {i.message}" for i in issues)


class VisualizeInput(BaseModel):
    concept: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"\S",
        description="The Concept's name. Reuse an existing name when it fits.",
    )
    idea: str = Field(
        min_length=1,
        max_length=1000,
        pattern=r"\S",
        description="The one idea the Visual must show.",
    )
    interaction: str = Field(
        min_length=1,
        max_length=500,
        pattern=r"\S",
        description=(
            "What the User should be able to do, e.g. 'drag the right-angle vertex'."
        ),
    )


class ReplyVisual:
    """Whether the Tutor's current reply has made its one ``visualize`` call.

    A reply is everything the Tutor says after one User message. It can span
    several loop runs: a Quiz pauses the run and its answer resumes the reply
    in a new one, and Retry continues an unfinished reply. So the gate lives
    here, where replies are known, not in the loop: ``TutorTurn`` seeds one
    from the reply's stored calls before each run (``visualized``) and sets it
    in ``current_reply_visual``.
    """

    __slots__ = ("_claimed",)

    def __init__(self, claimed: bool = False) -> None:
        self._claimed = claimed

    def claim(self) -> bool:
        """Claim the reply's Visual: True for the first caller only. Calls
        claim before their first ``await``, so of two calls in one response
        the first one runs."""
        if self._claimed:
            return False
        self._claimed = True
        return True


current_reply_visual: ContextVar[ReplyVisual | None] = ContextVar(
    "current_reply_visual", default=None
)
"""The running reply's gate. Unset outside a Tutor reply, where nothing limits
``visualize``."""


def visualized(history: Sequence[ApiMessage]) -> bool:
    """Whether the reply at the end of ``history`` already made a valid
    ``visualize`` call. The reply starts after the last user-role message that
    is more than tool results: the User's message (with its context message),
    not a Quiz answer or a tail repair, which continue the same reply. An
    invalid call claimed nothing, as when it was first made."""
    start = next(
        (
            i + 1
            for i in range(len(history) - 1, -1, -1)
            if history[i]["role"] == "user"
            and any(b.get("type") != "tool_result" for b in history[i]["content"])
        ),
        0,
    )
    return any(
        _is_valid_visualize(block)
        for message in history[start:]
        if message["role"] == "assistant"
        for block in message["content"]
    )


def _is_valid_visualize(block: ContentBlock) -> bool:
    if block.get("type") != "tool_use" or block.get("name") != VISUALIZE:
        return False
    try:
        VisualizeInput.model_validate(block.get("input") or {})
    except ValidationError:
        return False
    return True


class CheckVisualInput(BaseModel):
    html: str = Field(
        min_length=1,
        description="A draft of the Visual's HTML, exactly as you would submit it.",
    )


class SubmittedVisual(BaseModel):
    """A ``submit_visual`` input's shape, without the syntax check: how a
    Visual that already passed it is read back. A stored Visual is not checked
    again, so a stricter grammar later never drops one already accepted."""

    title: str = Field(
        min_length=1,
        max_length=120,
        pattern=r"\S",
        description="A short title for the Visual.",
    )
    caption: str = Field(
        min_length=1,
        max_length=1000,
        pattern=r"\S",
        description=(
            "One or two sentences naming every control and what it changes, "
            "e.g. 'Drag the angle slider to change the launch angle.'"
        ),
    )
    # No size cap: the Visualizer's max_tokens is the only bound (ADR-0010).
    html: str = Field(
        min_length=1,
        pattern=r"\S",
        description=(
            "The Visual's body markup: vanilla HTML with inline <style> and "
            "<script>, no external resources."
        ),
    )


class SubmitVisualInput(SubmittedVisual):
    """``submit_visual``'s input: the shape, and HTML that passes the check."""

    @field_validator("html")
    @classmethod
    def _passes_the_syntax_check(cls, html: str) -> str:
        """The same check as ``check_visual``. Failing it makes the submit an
        ``is_error`` result rather than the run's end: a final call counts only
        when its input validates, so the Visualizer fixes the page and resubmits."""
        issues = check_html_syntax(html)
        if issues:
            raise ValueError(
                "the HTML has syntax errors. Fix each one and submit again.\n"
                + describe_issues(issues)
            )
        return html


CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"
"""Inline script and style only: every fetch, image, font and frame is blocked."""

# Mirrors the app's theme (app/static/style.css) so a Visual looks native. The
# Visualizer prompt lists these variables; keep the two in step.
BASE_STYLESHEET = """\
:root { color-scheme: light dark; --bg: #fff; --fg: #1d1d1f; --muted: #6e6e73;
  --line: #e5e5ea; --accent: #2b59c3; --user: #f2f4f8; --error: #c0392b; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #161618; --fg: #ececf0; --muted: #9a9aa2; --line: #2c2c31;
    --accent: #7aa2ff; --user: #222228; --error: #ff6b5b; }
}
* { box-sizing: border-box; }
body { margin: 0; padding: 12px; font: 15px/1.5 system-ui, sans-serif;
  background: var(--bg); color: var(--fg); }
button, input, select, textarea { font: inherit; color: inherit; }
"""

# Tells the parent page that the Visual broke, once, so it can swap the frame
# for the broken notice (app/static/app.js listens for "visual-error"). The
# target origin is "*" because this opaque-origin frame can't name the app's
# origin; the message carries only the error text. The parent checks the
# message's source frame, and nothing stores the error or sends it to the
# Tutor (ADR-0010).
ERROR_REPORTER = """\
(() => {
  let sent = false;
  const report = (message) => {
    if (sent) return;
    sent = true;
    parent.postMessage({ type: "visual-error", message: String(message) }, "*");
  };
  addEventListener("error", (e) => report(e.message || "Script error"));
  addEventListener("unhandledrejection", (e) => report(e.reason?.message ?? e.reason));
})();
"""

# Everything before the model's markup, in order. The CSP meta must come first:
# it governs only what follows it. The error reporter comes before the model's
# scripts, so it is listening when they run.
_FRAME_HEAD: tuple[str, ...] = (
    '<meta charset="utf-8">',
    f'<meta http-equiv="Content-Security-Policy" content="{CSP}">',
    f"<style>\n{BASE_STYLESHEET}</style>",
    f"<script>\n{ERROR_REPORTER}</script>",
)


def frame_document(html: str) -> str:
    """The page an iframe's ``srcdoc`` shows: the security wrapper and base
    styles, then ``html`` verbatim. A model page that brings its own
    ``<!doctype>``, ``<html>`` or ``<head>`` still lands after the CSP: the
    parser ignores the stray doctype and merges the extra tags."""
    head = "".join(_FRAME_HEAD)
    return f"<!doctype html><html><head>{head}</head><body>{html}</body></html>"


@dataclass(frozen=True, slots=True)
class Visual:
    """A Visual as the browser renders it, keyed by the Tutor's ``visualize``
    call so the card sits at that call's position."""

    tool_use_id: str
    title: str
    caption: str
    document: str

    @classmethod
    def of(cls, tool_use_id: str, submitted: SubmittedVisual) -> Visual:
        return cls(
            tool_use_id,
            submitted.title,
            submitted.caption,
            frame_document(submitted.html),
        )

    def trace(self) -> dict[str, str]:
        """The streamed ``visualize`` result: the Visual, never sent to a
        model. The result event already carries ``tool_use_id``."""
        visual = asdict(self)
        del visual["tool_use_id"]
        return visual


def stored_visual(
    tool_use_id: str, messages: Sequence[dict[str, Any]]
) -> Visual | None:
    """The Visual a completed Visualizer run submitted, from its stored
    messages: the last ``submit_visual`` in its last response, as
    ``SubagentRunner`` picks its result. None when there is none.

    Only the shape is read: the syntax check ran when the run accepted the
    Visual, and a stricter grammar later must not drop it. A failed submit
    after the accepted one in the same response would be misread; the
    Visualizer submits once per response, so that case is accepted."""
    last = next((m for m in reversed(messages) if m.get("role") == "assistant"), None)
    if last is None:
        return None
    blocks: list[dict[str, Any]] = last.get("content") or []
    for block in reversed(blocks):
        if block.get("type") != "tool_use" or block.get("name") != SUBMIT_VISUAL:
            continue
        try:
            submitted = SubmittedVisual.model_validate(block.get("input") or {})
        except ValidationError:
            continue
        return Visual.of(tool_use_id, submitted)
    return None
