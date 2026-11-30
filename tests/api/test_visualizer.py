"""Seam 1: the Tutor asks a Visualizer Subagent for a Visual and the User sees it."""

import json
import sqlite3
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.ports import ContentBlock
from tests.api.conftest import parse_sse, send
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall

API = "/api/v1/conversations"

# A marker only the model's own markup holds, so tests can find where it lands.
MODEL_HTML = (
    '<div id="model-marker"><input type="range" id="angle"></div>'
    "<script>document.getElementById('angle').oninput = () => {};</script>"
)
SUBMIT = {
    "title": "Projectile range",
    "caption": "Drag the angle slider to change the launch angle.",
    "html": MODEL_HTML,
}


def visualize(
    concept: str = "Projectile motion",
    idea: str = "Range peaks at a 45 degree launch angle.",
    interaction: str = "Change the launch angle with a slider.",
) -> ToolCall:
    return ToolCall(
        "visualize", {"concept": concept, "idea": idea, "interaction": interaction}
    )


def submit_visual(**overrides: Any) -> ToolCall:
    return ToolCall("submit_visual", {**SUBMIT, **overrides})


async def converse(client: httpx.AsyncClient, text: str) -> tuple[str, str]:
    cid = (await client.post(API)).json()["id"]
    return cid, await send(client, cid, text)


def result_for(model: ScriptedModelClient, tool_use_id: str) -> ContentBlock:
    blocks = model.requests[-1].messages[-1]["content"]
    return next(b for b in blocks if b.get("tool_use_id") == tool_use_id)


async def test_visualize_runs_an_isolated_visualizer_and_streams_the_visual(
    client: httpx.AsyncClient, model: ScriptedModelClient, settings: Settings
) -> None:
    model.script(
        ScriptedReply("Let me show you.", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("Raise the angle past 45 degrees and watch the range drop."),
    )

    _, body = await converse(client, "Why is 45 degrees the best angle?")

    visualizer = model.requests[1]
    assert len(visualizer.messages) == 1
    brief = visualizer.messages[0]["content"][0]["text"]
    assert "Projectile motion" in brief
    assert "Range peaks at a 45 degree launch angle." in brief
    assert "Change the launch angle with a slider." in brief
    assert "Why is 45 degrees" not in json.dumps(visualizer.messages)
    assert [t["name"] for t in visualizer.tools] == ["check_visual", "submit_visual"]
    assert visualizer.model == settings.visualizer_model
    assert visualizer.effort == settings.visualizer_effort
    assert visualizer.max_tokens == settings.visualizer_max_tokens

    events = parse_sse(body)
    names = [n for n, _ in events]
    tool_use_id = next(d for n, d in events if n == "tool_call")["id"]
    start, end = names.index("subagent_start"), names.index("subagent_end")
    assert events[start][1]["agent"] == "visualizer"
    assert events[start][1]["parent_tool_use_id"] == tool_use_id
    assert events[end][1]["status"] == "completed"
    run_id = events[start][1]["run_id"]
    nested = events[start : end + 1]
    assert all(d["run_id"] == run_id for _, d in nested)
    assert ("submit_visual", run_id) in [
        (d["name"], d["run_id"]) for n, d in nested if n == "tool_call"
    ]

    result = next(
        d for n, d in events if n == "tool_result" and d["tool_use_id"] == tool_use_id
    )
    assert result["run_id"] is None
    assert result["is_error"] is False
    visual = result["content"]
    assert set(visual) == {"title", "caption", "document"}
    assert visual["title"] == SUBMIT["title"]
    assert visual["caption"] == SUBMIT["caption"]
    assert MODEL_HTML in visual["document"]


async def test_the_tutor_gets_only_the_title_and_caption(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("Try the slider."),
    )

    _, body = await converse(client, "Show me projectile range")

    tool_use_id = next(d for n, d in parse_sse(body) if n == "tool_call")["id"]
    result = result_for(model, tool_use_id)
    assert not result.get("is_error")
    (block,) = result["content"]
    assert block["type"] == "text"
    assert SUBMIT["title"] in block["text"]
    assert SUBMIT["caption"] in block["text"]
    tutor_request = json.dumps(model.requests[-1].messages)
    assert "model-marker" not in tutor_request
    assert "Content-Security-Policy" not in tutor_request


FULL_PAGE = (
    "<!doctype html><html><head><title>Mine</title>"
    '<meta http-equiv="Content-Security-Policy" content="default-src *">'
    f"</head><body>{MODEL_HTML}</body></html>"
)


@pytest.mark.parametrize("html", [MODEL_HTML, FULL_PAGE], ids=["body", "full-page"])
async def test_the_framed_document_puts_the_csp_and_base_styles_first(
    client: httpx.AsyncClient, model: ScriptedModelClient, html: str
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual(html=html)]),
        ScriptedReply("Try it."),
    )

    _, body = await converse(client, "Show me")

    document = next(d for n, d in parse_sse(body) if n == "tool_result")["content"][
        "document"
    ]
    csp = (
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "script-src 'unsafe-inline'; style-src 'unsafe-inline'\">"
    )
    model_starts = document.index(html)
    assert document.index(csp) < model_starts
    # The base stylesheet: the app's colour variables, for light and dark.
    for marker in ("--accent", "--fg", "--bg", "prefers-color-scheme: dark"):
        assert document.index(marker) < model_starts
    assert document.lower().startswith("<!doctype html>")


async def test_a_reloaded_conversation_holds_the_visual_and_mastery_is_unchanged(
    client: httpx.AsyncClient, model: ScriptedModelClient, settings: Settings
) -> None:
    model.script(
        ScriptedReply("Here it is.", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("Try the slider."),
    )

    cid, body = await converse(client, "Show me projectile range")

    events = parse_sse(body)
    tool_use_id = next(d for n, d in events if n == "tool_call")["id"]
    streamed = next(d for n, d in events if n == "tool_result")["content"]
    detail = (await client.get(f"{API}/{cid}")).json()
    assert detail["visuals"] == [{"tool_use_id": tool_use_id, **streamed}]
    (run,) = detail["agent_runs"]
    assert (run["agent"], run["status"]) == ("visualizer", "completed")
    assert run["parent_tool_use_id"] == tool_use_id

    db = settings.database_url.removeprefix("sqlite+aiosqlite:///")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM learning_events").fetchone() == (0,)
        assert conn.execute("SELECT key, mastery FROM concepts").fetchall() == []


async def test_a_stored_visual_loads_without_a_new_syntax_check(
    client: httpx.AsyncClient, model: ScriptedModelClient, settings: Settings
) -> None:
    # Accepted once, a Visual stays: a stricter check later must not drop it.
    model.script(
        ScriptedReply("Here it is.", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("Try the slider."),
    )
    cid, _ = await converse(client, "Show me projectile range")
    db = settings.database_url.removeprefix("sqlite+aiosqlite:///")
    with sqlite3.connect(db) as conn:
        (raw,) = conn.execute("SELECT messages FROM agent_runs").fetchone()
        stored = raw.replace("oninput = () => {};", "oninput = () => {};}")
        assert stored != raw
        conn.execute("UPDATE agent_runs SET messages = ?", (stored,))

    detail = (await client.get(f"{API}/{cid}")).json()

    (visual,) = detail["visuals"]
    assert "oninput = () => {};}" in visual["document"]


@pytest.mark.parametrize(
    "call",
    [visualize(concept="  "), visualize(idea=""), visualize(interaction="x" * 501)],
    ids=["blank-concept", "empty-idea", "long-interaction"],
)
async def test_an_invalid_brief_starts_no_visualizer(
    client: httpx.AsyncClient, model: ScriptedModelClient, call: ToolCall
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[call]),
        ScriptedReply("I will explain in words."),
    )

    cid, body = await converse(client, "Show me")

    tool_use_id = next(d for n, d in parse_sse(body) if n == "tool_call")["id"]
    assert result_for(model, tool_use_id)["is_error"] is True
    assert "subagent_start" not in [n for n, _ in parse_sse(body)]
    detail = (await client.get(f"{API}/{cid}")).json()
    assert (detail["agent_runs"], detail["visuals"]) == ([], [])


async def test_a_conversation_without_visuals_has_none(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("Plain words."))

    cid, _ = await converse(client, "Hi")

    assert (await client.get(f"{API}/{cid}")).json()["visuals"] == []
