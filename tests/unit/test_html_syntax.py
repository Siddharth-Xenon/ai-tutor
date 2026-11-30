"""Seam 3: the syntax check as a pure function over an input table.

Whole HTML page in, syntax errors out, each at a 1-based line and column of
the whole page.
"""

import pytest

from app.utils.html_syntax import SyntaxIssue, check_html_syntax

MODERN_JS_PAGE = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Slope</title></head>
<body>
<input id="m" type="range" min="0" max="10">
<output id="out"></output>
<script>
class Line {
  #m = 1;
  constructor(m) { this.#m = m ?? 1; }
  at(x) { return this.#m * x; }
}
const el = document.querySelector("#m");
el?.addEventListener("input", (e) => {
  const line = new Line(Number(e.target?.value));
  document.getElementById("out").textContent = `y = ${line.at(2)}`;
});
</script>
</body>
</html>
"""

SECOND_SCRIPT_BROKEN_PAGE = """\
<script>
const a = 1;
</script>
<p>Between</p>
<script>
const b = 2;
}
</script>
<script>const c = 3;</script>
"""

# Module-only syntax: export and top-level await.
MODULE_PAGE = """\
<canvas id="c"></canvas>
<script type="module">
export const ready = await Promise.resolve(true);
const ctx = document.getElementById("c")?.getContext("2d");
</script>
"""

CASES: list[tuple[str, str, list[tuple[int, int]]]] = [
    ("valid modern JS", MODERN_JS_PAGE, []),
    # The script body starts after 17 characters of line 1, so the error at
    # `let` sits at column 18 of the page, not column 1 of the script.
    ("unclosed brace", "<p>Hi</p><script>let x = {</script>", [(1, 18)]),
    # An attribute with `=` and no value: the error is the dangling `=`.
    ("broken tag", '<p>Hi</p>\n<input type="range" min=>\n', [(2, 24)]),
    # The stray `}` is line 2 of the second script but line 7 of the page.
    ("only the second script broken", SECOND_SCRIPT_BROKEN_PAGE, [(7, 1)]),
    ("empty page", "", []),
    ("module script", MODULE_PAGE, []),
    # Far deeper than Python's recursion limit: the walk must not recurse.
    ("deeply nested script", f"<script>x = {'[' * 5000}{']' * 5000};</script>", []),
    (
        "deeply nested broken script",
        f"<script>x = {'[' * 5000}{']' * 5000};\n}}</script>",
        [(2, 1)],
    ),
    # Shaders, templates and data blocks are not JavaScript, and the first two
    # fail to parse as it: their bodies go unchecked.
    (
        "shader block",
        '<script type="x-shader/x-vertex">attribute vec4 p;\n'
        "void main() { gl_Position = p; }</script>",
        [],
    ),
    (
        "template block",
        '<script type="text/template">Hi {{name}}, you have {{n}} items</script>',
        [],
    ),
    ("JSON data block", '<script type="application/json">{"a": 1</script>', []),
    # Every JavaScript type is checked, matched as the browser does.
    ("text/javascript script", '<script type="text/javascript">}</script>', [(1, 32)]),
    (
        "application/javascript",
        "<script type='application/javascript'>}</script>",
        [(1, 39)],
    ),
    ("upper-case module", "<script type=MODULE>}</script>", [(1, 21)]),
    ("empty type", '<script type="">}</script>', [(1, 17)]),
]


@pytest.mark.parametrize(
    ("html", "expected"),
    [(html, expected) for _, html, expected in CASES],
    ids=[name for name, _, _ in CASES],
)
def test_reports_errors_at_page_positions(
    html: str, expected: list[tuple[int, int]]
) -> None:
    issues: list[SyntaxIssue] = check_html_syntax(html)

    assert [(i.line, i.column) for i in issues] == expected


MESSAGE_CASES: list[tuple[str, str]] = [
    # An ERROR node names the language and quotes where parsing broke.
    ("<input min=>", "HTML syntax error at `=`"),
    ("<script>let a = 1;\n}</script>", "JavaScript syntax error at `}`"),
    # A MISSING node names the token the parser had to invent.
    ("<script>if (a { }</script>", "JavaScript: missing `)`"),
    ("<div>x</div", "HTML: missing `>`"),
    # Error text is cut to its first line, then to 30 characters.
    (
        "<script>x = {a: 1, b: 2, c: 3, d: 4, e: 5, f: 6\n</script>",
        "JavaScript syntax error at `x = {a: 1, b: 2, c: 3, d: 4, e…`",
    ),
]


@pytest.mark.parametrize(("html", "message"), MESSAGE_CASES)
def test_message_says_what_broke(html: str, message: str) -> None:
    assert [i.message for i in check_html_syntax(html)] == [message]


def test_non_ascii_text_counts_characters_not_bytes() -> None:
    # "é" is two bytes in UTF-8 but one column in an editor.
    issues = check_html_syntax("<p>café</p><script>}</script>")

    assert [(i.line, i.column) for i in issues] == [(1, 20)]
