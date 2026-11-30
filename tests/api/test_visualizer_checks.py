"""Seam 1: the Visualizer's syntax checks, through the HTTP API.

The Visualizer checks drafts with ``check_visual`` and only a ``submit_visual``
whose HTML passes the same check ends its run.
"""

from typing import Any

import httpx

from app.core.config import Settings
from app.core.ports import ContentBlock
from tests.api.conftest import parse_sse, send
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall

API = "/api/v1/conversations"

# Line 3 opens a parenthesis it never closes: the JavaScript grammar reports a
# missing `)` at line 3, column 13 of the page.
BROKEN = "<p>Angle</p>\n<script>\nconst a = (1;\n</script>"
FIXED = "<p>Angle</p>\n<script>\nconst a = (1);\n</script>"


def visualize() -> ToolCall:
    return ToolCall(
        "visualize",
        {
            "concept": "Projectile motion",
            "idea": "Range peaks at a 45 degree launch angle.",
            "interaction": "Change the launch angle with a slider.",
        },
    )


def check_visual(html: str) -> ToolCall:
    return ToolCall("check_visual", {"html": html})


def submit_visual(html: str) -> ToolCall:
    return ToolCall(
        "submit_visual",
        {
            "title": "Projectile range",
            "caption": "Drag the angle slider to change the launch angle.",
            "html": html,
        },
    )


async def converse(client: httpx.AsyncClient, text: str) -> tuple[str, str]:
    cid = (await client.post(API)).json()["id"]
    return cid, await send(client, cid, text)


def results_in(model: ScriptedModelClient, request: int) -> list[ContentBlock]:
    """The tool results the model got at the start of request ``request``."""
    blocks: list[ContentBlock] = model.requests[request].messages[-1]["content"]
    return [b for b in blocks if b.get("type") == "tool_result"]


def nested_results(events: list[tuple[str, Any]], tool: str) -> list[dict[str, Any]]:
    """The streamed results of every nested ``tool`` call, in order."""
    ids = [
        d["id"]
        for n, d in events
        if n == "tool_call" and d["name"] == tool and d["run_id"] is not None
    ]
    return [d for n, d in events if n == "tool_result" and d["tool_use_id"] in ids]


async def test_the_visualizer_checks_a_broken_draft_fixes_it_and_submits(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[check_visual(BROKEN)]),
        ScriptedReply("", tool_calls=[check_visual(FIXED)]),
        ScriptedReply("", tool_calls=[submit_visual(FIXED)]),
        ScriptedReply("Try the slider."),
    )

    cid, body = await converse(client, "Show me projectile range")

    assert sorted(t["name"] for t in model.requests[1].tools) == [
        "check_visual",
        "submit_visual",
    ]
    # What the Visualizer read back: the error and its place, then no errors.
    (broken,) = results_in(model, 2)
    assert not broken.get("is_error")
    broken_text = broken["content"][0]["text"]
    assert "line 3, column 13" in broken_text.lower()
    assert "missing `)`" in broken_text
    (fixed,) = results_in(model, 3)
    assert "no errors" in fixed["content"][0]["text"].lower()

    # The checks and their findings are in the nested Trace.
    events = parse_sse(body)
    checks = nested_results(events, "check_visual")
    assert [c["content"] for c in checks] == [
        {"errors": [{"line": 3, "column": 13, "message": "JavaScript: missing `)`"}]},
        {"errors": []},
    ]
    assert all(c["is_error"] is False and c["run_id"] for c in checks)

    end = next(d for n, d in events if n == "subagent_end")
    assert end["status"] == "completed"
    visual = next(d for n, d in events if n == "tool_result" and d["run_id"] is None)[
        "content"
    ]
    assert FIXED in visual["document"]
    detail = (await client.get(f"{API}/{cid}")).json()
    assert [v["title"] for v in detail["visuals"]] == ["Projectile range"]


async def test_a_submit_that_fails_the_check_is_an_error_and_the_run_continues(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[visualize()]),
        ScriptedReply("", tool_calls=[submit_visual(BROKEN)]),
        ScriptedReply("", tool_calls=[submit_visual(FIXED)]),
        ScriptedReply("Try the slider."),
    )

    cid, body = await converse(client, "Show me projectile range")

    (rejected,) = results_in(model, 2)
    assert rejected["is_error"] is True
    rejected_text = rejected["content"][0]["text"]
    assert "line 3, column 13" in rejected_text.lower()
    assert "missing `)`" in rejected_text

    events = parse_sse(body)
    submits = nested_results(events, "submit_visual")
    assert [s["is_error"] for s in submits] == [True]
    end = next(d for n, d in events if n == "subagent_end")
    assert end["status"] == "completed"
    visual = next(d for n, d in events if n == "tool_result" and d["run_id"] is None)[
        "content"
    ]
    assert FIXED in visual["document"]
    assert BROKEN not in visual["document"]
    detail = (await client.get(f"{API}/{cid}")).json()
    (stored,) = detail["visuals"]
    assert FIXED in stored["document"]


async def test_a_visualizer_that_never_passes_ends_capped_and_the_tutor_gets_an_error(
    client: httpx.AsyncClient, model: ScriptedModelClient, settings: Settings
) -> None:
    model.script(
        ScriptedReply("", tool_calls=[visualize()]),
        *(
            ScriptedReply("", tool_calls=[submit_visual(BROKEN)])
            for _ in range(settings.subagent_max_tool_rounds)
        ),
        ScriptedReply("I will explain it in words."),
    )

    cid, body = await converse(client, "Show me projectile range")

    events = parse_sse(body)
    tool_use_id = next(d for n, d in events if n == "tool_call")["id"]
    end = next(d for n, d in events if n == "subagent_end")
    assert end["status"] == "capped"
    result = next(b for b in results_in(model, -1) if b["tool_use_id"] == tool_use_id)
    assert result["is_error"] is True
    assert "without a Visual" in result["content"][0]["text"]
    detail = (await client.get(f"{API}/{cid}")).json()
    assert detail["visuals"] == []
    assert [r["status"] for r in detail["agent_runs"]] == ["capped"]
