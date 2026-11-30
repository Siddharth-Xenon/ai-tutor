"""Syntax check for a whole HTML page and its inline scripts.

The page is parsed with tree-sitter's HTML grammar, then the body of each
``<script>`` with its JavaScript grammar. Every ``ERROR`` or ``MISSING`` node
in either tree is one reported issue. tree-sitter is a parser, not an engine:
this catches syntax errors only, never runtime ones (ADR-0010).
"""

from dataclasses import dataclass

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
    """Return every syntax error in ``html`` in page order, or ``[]``."""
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
    return [
        _issue(source, offset, _message(language, node))
        for offset, language, node in errors
    ]


def _error_nodes(node: Node) -> list[Node]:
    """Every ERROR or MISSING node under ``node``, in document order."""
    found = [node] if node.is_error or node.is_missing else []
    for child in node.children:
        found.extend(_error_nodes(child))
    return found


def _script_bodies(document: Node) -> list[Node]:
    """The ``raw_text`` body of every ``<script>`` element in the page."""
    bodies: list[Node] = []
    stack = [document]
    while stack:
        node = stack.pop()
        if node.type == "script_element":
            bodies.extend(c for c in node.children if c.type == "raw_text")
        stack.extend(node.children)
    return bodies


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
