"""Seam 1: a reloaded Conversation, and a demo replay, hold its Visuals.

``visuals`` on the Conversation detail is built from completed Visualizer runs
only, framed the same way as the live stream, and keyed by the Tutor's
``visualize`` call so the UI can place each card there.
"""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.container import Container, build_container
from app.main import create_app, prepare
from tests.api.conftest import fake_container, parse_sse, send
from tests.fakes.extractor import FakeExtractor
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall
from tests.fakes.vectors import FakeEmbedder, FakeVectorStore

API = "/api/v1/conversations"

SUBMIT = {
    "title": "Projectile range",
    "caption": "Drag the angle slider to change the launch angle.",
    "html": '<input type="range" id="angle"><p id="range">0 m</p>',
}
VISUALIZE = ToolCall(
    "visualize",
    {
        "concept": "Projectile motion",
        "idea": "Range peaks at a 45 degree launch angle.",
        "interaction": "Change the launch angle with a slider.",
    },
)


def submit_visual(**overrides: Any) -> ToolCall:
    return ToolCall("submit_visual", {**SUBMIT, **overrides})


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # One tool round, so a Visualizer that keeps failing its submit is capped.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        upload_dir=str(tmp_path / "uploads"),
        subagent_max_tool_rounds=1,
    )


async def converse(client: httpx.AsyncClient, text: str) -> tuple[str, str]:
    cid = (await client.post(API)).json()["id"]
    return cid, await send(client, cid, text)


@pytest.mark.parametrize(
    ("visualizer", "status"),
    [
        # A valid submit_visual is stored in these runs' messages, but the
        # response was cut off or refused, so the run did not complete.
        (
            ScriptedReply("", stop_reason="max_tokens", tool_calls=[submit_visual()]),
            "failed",
        ),
        (
            ScriptedReply("", stop_reason="refusal", tool_calls=[submit_visual()]),
            "refused",
        ),
        (ScriptedReply("", tool_calls=[submit_visual(title="")]), "capped"),
        (ScriptedReply("I cannot draw that."), "failed"),
    ],
    ids=["cut-off", "refused", "capped", "no-submit"],
)
async def test_an_incomplete_visualizer_run_leaves_no_visual(
    client: httpx.AsyncClient,
    model: ScriptedModelClient,
    visualizer: ScriptedReply,
    status: str,
) -> None:
    model.script(
        ScriptedReply("Let me show you.", tool_calls=[VISUALIZE]),
        visualizer,
        ScriptedReply("I will explain in words instead."),
    )

    cid, _ = await converse(client, "Why is 45 degrees the best angle?")

    detail = (await client.get(f"{API}/{cid}")).json()
    assert [(r["agent"], r["status"]) for r in detail["agent_runs"]] == [
        ("visualizer", status)
    ]
    assert detail["visuals"] == []


async def test_stop_while_the_visualizer_works_leaves_no_visual(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    started = asyncio.Event()
    model.script(
        ScriptedReply("Let me show you.", tool_calls=[VISUALIZE]),
        ScriptedReply("Drawing the slider", hold=started),
    )
    cid = (await client.post(API)).json()["id"]

    request = asyncio.create_task(send(client, cid, "Show me projectile range"))
    await asyncio.wait_for(started.wait(), timeout=2)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request

    detail = (await client.get(f"{API}/{cid}")).json()
    assert [(r["agent"], r["status"]) for r in detail["agent_runs"]] == [
        ("visualizer", "cancelled")
    ]
    assert detail["visuals"] == []


async def reopen(settings: Settings, cid: str) -> dict[str, Any]:
    """The Conversation as a restarted app serves it: from the database alone."""
    restarted = fake_container(settings)
    await prepare(restarted)
    transport = httpx.ASGITransport(app=create_app(restarted))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        detail: dict[str, Any] = (await c.get(f"{API}/{cid}")).json()
    await restarted.database.dispose()
    return detail


async def test_a_reopened_conversation_holds_each_completed_visual_at_its_call(
    client: httpx.AsyncClient, model: ScriptedModelClient, settings: Settings
) -> None:
    model.script(
        # Turn 1: the Visualizer is cut off, so there is no Visual.
        ScriptedReply("First try.", tool_calls=[VISUALIZE]),
        ScriptedReply("", stop_reason="max_tokens", tool_calls=[submit_visual()]),
        ScriptedReply("That did not work."),
        # Turn 2: text, the Visual, then more text in the same reply.
        ScriptedReply("Here it is.", tool_calls=[VISUALIZE]),
        ScriptedReply("", tool_calls=[submit_visual()]),
        ScriptedReply("Raise the angle past 45 degrees."),
    )
    cid, _ = await converse(client, "Show me projectile range")
    events = parse_sse(await send(client, cid, "Try again"))
    tool_use_id = next(d for n, d in events if n == "tool_call")["id"]
    streamed = next(
        d for n, d in events if n == "tool_result" and d["tool_use_id"] == tool_use_id
    )["content"]

    detail = await reopen(settings, cid)

    # The same framed page as the live stream, keyed by the second call.
    assert detail["visuals"] == [{"tool_use_id": tool_use_id, **streamed}]
    calls = [
        b["id"]
        for m in detail["messages"]
        if m["role"] == "assistant"
        for b in m["content"]
        if b["type"] == "tool_use" and b["name"] == "visualize"
    ]
    assert len(calls) == 2
    assert calls[1] == tool_use_id
    assert [r["status"] for r in detail["agent_runs"]] == ["failed", "completed"]


# ---------------------------------------------------------------------------
# Demo mode: a recorded Conversation with a Visual, played back with no keys.

TEACH = "Why is 45 degrees the best angle?"


@pytest.fixture
def db_settings(tmp_path: Path) -> Settings:
    """One database for the recording and the demo that plays it back."""
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'demo.db'}",
    )


async def serve(container: Container) -> AsyncIterator[httpx.AsyncClient]:
    await prepare(container)
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await container.database.dispose()


@pytest.fixture
async def recorded(db_settings: Settings) -> str:
    """A turn whose reply holds a Visual, recorded through the real app."""
    model = ScriptedModelClient(
        [
            ScriptedReply("Let me show you.", tool_calls=[VISUALIZE]),
            ScriptedReply("", tool_calls=[submit_visual()]),
            ScriptedReply("Raise the angle past 45 degrees."),
        ]
    )
    async for client in serve(fake_container(db_settings, model=model)):
        cid, _ = await converse(client, TEACH)
        return cid
    raise AssertionError("unreachable")


def armed[T: FakeExtractor | FakeEmbedder | FakeVectorStore](fake: T) -> T:
    """Arms the fake's one-shot failure: the first call raises and disarms it."""
    fake.fail_next = AssertionError("Demo playback must not reach this port.")
    return fake


@pytest.fixture
async def demo(db_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    # Demo mode's own replay model and no-op tracer; every other port fails
    # if called, and one still armed at teardown was never reached.
    fakes = (armed(FakeExtractor()), armed(FakeEmbedder()), armed(FakeVectorStore()))
    extractor, embedder, store = fakes
    container = build_container(
        db_settings,
        demo_mode=True,
        replay_delay_s=0,
        extractor=extractor,
        embedder=embedder,
        vector_store=store,
    )
    async for client in serve(container):
        yield client
    assert all(fake.fail_next is not None for fake in fakes)


def assert_is_the_visual(visual: dict[str, Any]) -> None:
    assert visual["title"] == SUBMIT["title"]
    assert visual["caption"] == SUBMIT["caption"]
    document: str = visual["document"]
    assert document.index('http-equiv="Content-Security-Policy"') < document.index(
        SUBMIT["html"]
    )
    assert document.index("--accent") < document.index(SUBMIT["html"])


async def test_the_recorded_conversation_opens_with_its_visual(
    recorded: str, demo: httpx.AsyncClient
) -> None:
    detail = (await demo.get(f"{API}/{recorded}")).json()

    (visual,) = detail["visuals"]
    assert_is_the_visual(visual)


async def test_demo_playback_of_a_visual_returns_it_in_visuals(
    recorded: str, demo: httpx.AsyncClient
) -> None:
    playback = await demo.post(f"/api/v1/demo/conversations/{recorded}/playback")
    cid = playback.json()["conversation_id"]

    events = parse_sse(await send(demo, cid, TEACH))

    tool_use_id = next(d for n, d in events if n == "tool_call")["id"]
    assert any(n == "subagent_end" and d["status"] == "completed" for n, d in events)
    detail = (await demo.get(f"{API}/{cid}")).json()
    (visual,) = detail["visuals"]
    assert visual["tool_use_id"] == tool_use_id
    assert_is_the_visual(visual)
    assert [(r["agent"], r["status"]) for r in detail["agent_runs"]] == [
        ("visualizer", "completed")
    ]
