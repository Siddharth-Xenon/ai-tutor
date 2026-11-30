"""Syntax check for a whole HTML page and its inline scripts.

The page is parsed with tree-sitter's HTML grammar, then the body of each
``<script>`` with its JavaScript grammar. Every ``ERROR`` or ``MISSING`` node
in either tree is one reported issue. tree-sitter is a parser, not an engine:
this catches syntax errors only, never runtime ones (ADR-0010).
"""

from dataclasses import dataclass
from functools import lru_cache

import tree_sitter_html
import tree_sitter_javascript
from tree_sitter import Language, Node, Parser

_HTML = Language(tree_sitter_html.language())
_JAVASCRIPT = Language(tree_sitter_javascript.language())

# How much of an ERROR node's text a message quotes.
_SNIPPET_CHARS = 30


@dataclass(frozen=True, slots=True)
class SyntaxIssue:
    """One syntax error, at a 1-based line and column of the whole page.

    The column counts characters, not bytes, so it matches what an editor
    (or a model reading the page) sees on non-ASCII lines.
    """

    line: int
    column: int
    message: str


def check_html_syntax(html: str) -> list[SyntaxIssue]:
    """Return every syntax error in ``html`` in page order, or ``[]``.

    Pure, so results are cached: one page is often checked several times in a
    row (a draft, then its submit, which the loop, the runner and the registry
    each validate), and each check after the first is a lookup."""
    return list(_check(html))


@lru_cache(maxsize=16)
def _check(html: str) -> tuple[SyntaxIssue, ...]:
    source = html.encode("utf-8")
    document = Parser(_HTML).parse(source).root_node

    # (absolute byte offset, language, node) for every error in the page.
    errors: list[tuple[int, str, Node]] = [
        (n.start_byte, "HTML", n) for n in _error_nodes(document)
    ]
    for body in _script_bodies(document):
        script = Parser(_JAVASCRIPT).parse(source[body.start_byte : body.end_byte])
        # JS offsets are relative to the script body; shift them onto the page.
        errors.extend(
            (body.start_byte + n.start_byte, "JavaScript", n)
            for n in _error_nodes(script.root_node)
        )

    errors.sort(key=lambda error: error[0])
    return tuple(
        _issue(source, offset, _message(language, node))
        for offset, language, node in errors
    )


def _error_nodes(root: Node) -> list[Node]:
    """Every ERROR or MISSING node under ``root``, in document order.

    Iterative, so a deeply nested script cannot exhaust Python's stack, and it
    enters only subtrees that ``has_error`` says hold an error."""
    found: list[Node] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            found.append(node)
        # Reversed, so the stack pops children in document order.
        stack.extend(c for c in reversed(node.children) if c.has_error)
    return found


def _script_bodies(document: Node) -> list[Node]:
    """The ``raw_text`` body of every JavaScript ``<script>`` in the page.

    A script whose ``type`` the browser would not run as JavaScript (a JSON
    data block, a shader, a template) is not parsed: its body is not code."""
    bodies: list[Node] = []
    stack = [document]
    while stack:
        node = stack.pop()
        if node.type == "script_element" and _is_javascript(node):
            bodies.extend(c for c in node.children if c.type == "raw_text")
        stack.extend(node.children)
    return bodies


# The JavaScript MIME type essences of the HTML standard, plus "module".
_JAVASCRIPT_TYPES = frozenset(
    {
        "module",
        "application/ecmascript",
        "application/javascript",
        "application/x-ecmascript",
        "application/x-javascript",
        "text/ecmascript",
        "text/javascript",
        "text/javascript1.0",
        "text/javascript1.1",
        "text/javascript1.2",
        "text/javascript1.3",
        "text/javascript1.4",
        "text/javascript1.5",
        "text/jscript",
        "text/livescript",
        "text/x-ecmascript",
        "text/x-javascript",
    }
)


def _is_javascript(script: Node) -> bool:
    """Whether the browser runs this ``<script>`` as JavaScript: its ``type``
    is missing, empty, a JavaScript MIME type or ``module``, compared as the
    HTML standard does (trimmed, ASCII case-insensitive)."""
    start = next((c for c in script.children if c.type == "start_tag"), None)
    if start is None:
        return True
    for attribute in start.children:
        if attribute.type != "attribute":
            continue
        name = next((c for c in attribute.children if c.type == "attribute_name"), None)
        if name is None or (name.text or b"").lower() != b"type":
            continue
        value = _attribute_value(attribute).strip().lower()
        return not value or value in _JAVASCRIPT_TYPES
    return True


def _attribute_value(attribute: Node) -> str:
    """An attribute's value, quoted or not; empty when it has none."""
    for child in attribute.children:
        if child.type == "attribute_value":
            return (child.text or b"").decode("utf-8", errors="replace")
        if child.type == "quoted_attribute_value":
            return _attribute_value(child)
    return ""


def _message(language: str, node: Node) -> str:
    """A short message: the token a MISSING node stands for, or the start of
    the text an ERROR node swallowed."""
    if node.is_missing:
        return f"{language}: missing `{node.type}`"
    text = (node.text or b"").decode("utf-8", errors="replace")
    first_line = text.split("\n", 1)[0].rstrip()
    if len(first_line) > _SNIPPET_CHARS:
        first_line = first_line[:_SNIPPET_CHARS] + "…"
    return f"{language} syntax error at `{first_line}`"


def _issue(source: bytes, offset: int, message: str) -> SyntaxIssue:
    """Turn a byte offset in the page into a 1-based line and character column."""
    line_start = source.rfind(b"\n", 0, offset) + 1
    line = source.count(b"\n", 0, offset) + 1
    column = len(source[line_start:offset].decode("utf-8", errors="replace")) + 1
    return SyntaxIssue(line, column, message)
