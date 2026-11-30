"""Seam 1: the framed page reports its own runtime errors to the parent page."""

import re

import httpx

from tests.api.conftest import parse_sse, send
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall

API = "/api/v1/conversations"

MODEL_HTML = (
    '<div id="model-marker"></div>'
    "<script>document.getElementById('missing').textContent = 'x';</script>"
)
CSP_META = '<meta http-equiv="Content-Security-Policy"'


async def framed_document(client: httpx.AsyncClient, model: ScriptedModelClient) -> str:
    model.script(
        ScriptedReply(
            "",
            tool_calls=[
                ToolCall(
                    "visualize",
                    {
                        "concept": "Projectile motion",
                        "idea": "Range peaks at 45 degrees.",
                        "interaction": "Change the angle with a slider.",
                    },
                )
            ],
        ),
        ScriptedReply(
            "",
            tool_calls=[
                ToolCall(
                    "submit_visual",
                    {"title": "Range", "caption": "Drag it.", "html": MODEL_HTML},
                )
            ],
        ),
        ScriptedReply("Try it."),
    )
    cid = (await client.post(API)).json()["id"]
    body = await send(client, cid, "Show me")
    result = next(d for n, d in parse_sse(body) if n == "tool_result")
    return result["content"]["document"]


async def test_the_framed_page_reports_runtime_errors_to_its_parent(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    document = await framed_document(client, model)

    scripts = re.findall(r"<script>(.*?)</script>", document, flags=re.DOTALL)
    reporter = next(s for s in scripts if "unhandledrejection" in s)
    assert 'addEventListener("error"' in reporter
    assert 'addEventListener("unhandledrejection"' in reporter
    # The parent's contract: a "visual-error" message posted to the parent.
    assert "parent.postMessage" in reporter
    assert '"visual-error"' in reporter
    # After the CSP (so the CSP governs it), before the model's markup (so it
    # is listening when the model's scripts run).
    at = document.index(reporter)
    assert document.index(CSP_META) < at < document.index(MODEL_HTML)
