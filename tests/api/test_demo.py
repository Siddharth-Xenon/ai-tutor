"""Seam 1: demo mode plays a recorded Conversation back with no keys.

The recording is made through the real app with fakes at the ports; the demo
container then runs on that database with its own replay model, and fakes
that fail when called at every other port.
"""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core import container as container_module
from app.core.config import Settings
from app.core.container import build_container
from app.core.exceptions import DemoReadOnlyError
from app.main import create_app, create_demo_app
from tests.api.conftest import fake_container, parse_sse, send
from tests.fakes.extractor import FakeExtractor
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall
from tests.fakes.vectors import FakeEmbedder, FakeVectorStore

API = "/api/v1/conversations"

QUIZ = {
    "concept": "Backpropagation",
    "questions": [
        {
            "prompt": "Which rule?",
            "options": ["Chain rule", "Bayes rule"],
            "correct_index": 0,
        },
        {
            "prompt": "Why does it work?",
            "options": ["Gradients compose", "Luck"],
            "correct_index": 0,
            "allow_free_text": True,
            "reference_answer": "Derivatives of composed functions multiply.",
        },
    ],
}
VERDICT = {"correct": True, "feedback": "Right: they multiply."}


@pytest.fixture
def db_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'demo.db'}",
    )


async def _client(container: Any) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(container)
    await container.database.create_all()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await container.database.dispose()


async def record(settings: Settings) -> str:
    """A teaching turn with search_sources, then a Quiz answered with an
    option and free text (one Grader run)."""
    model = ScriptedModelClient(
        [
            ScriptedReply(
                "Let me look.",
                tool_calls=[ToolCall("search_sources", {"query": "backprop"})],
            ),
            ScriptedReply(
                "Backprop applies the chain rule. Quick check:",
                tool_calls=[ToolCall("ask_quiz", QUIZ)],
            ),
            ScriptedReply(
                "",
                tool_calls=[ToolCall("submit_grade", VERDICT)],
            ),
            ScriptedReply("Well done on both."),
        ]
    )
    container = fake_container(settings, model=model)
    async for client in _client(container):
        cid = (await client.post(API)).json()["id"]
        events = parse_sse(await send(client, cid, "Teach me backprop"))
        pending = next(d for e, d in events if e == "quiz_pending")
        response = await client.post(
            f"{API}/{cid}/quiz",
            json={
                "tool_use_id": pending["tool_use_id"],
                "answers": [{"option": 0}, {"text": "The derivatives multiply."}],
            },
        )
        assert response.status_code == 200
        return cid
    raise AssertionError("unreachable")


@pytest.fixture
async def recorded(db_settings: Settings) -> str:
    return await record(db_settings)


def armed[T: FakeExtractor | FakeEmbedder | FakeVectorStore](fake: T) -> T:
    """Arms the fake's one-shot failure: the first call raises and disarms it."""
    fake.fail_next = AssertionError("Demo playback must not reach this port.")
    return fake


@pytest.fixture
async def demo(db_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    # Built here, not with fake_container: the model and tracer must stay demo
    # mode's own (replay, no-op). Every other port is an armed fake; one still
    # armed at teardown was never called, so playback reached none of them.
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
    async for client in _client(container):
        yield client
    assert all(fake.fail_next is not None for fake in fakes)


def text_of(events: list[tuple[str, dict[str, Any]]]) -> str:
    return "".join(d["text"] for e, d in events if e == "text_delta")


async def test_demo_mode_says_so(demo: httpx.AsyncClient) -> None:
    assert (await demo.get("/api/v1/demo")).json() == {"enabled": True}


async def test_recorded_conversation_opens_with_reply_and_trace(
    recorded: str, demo: httpx.AsyncClient
) -> None:
    body = (await demo.get(f"{API}/{recorded}")).json()
    texts = [
        b["text"]
        for m in body["messages"]
        for b in m["content"]
        if m["role"] == "assistant" and b["type"] == "text"
    ]
    assert texts[-1] == "Well done on both."
    assert [r["agent"] for r in body["agent_runs"]] == ["grader"]


async def test_playback_script_holds_the_users_steps(
    recorded: str, demo: httpx.AsyncClient
) -> None:
    response = await demo.post(f"/api/v1/demo/conversations/{recorded}/playback")
    assert response.status_code == 201
    body = response.json()
    assert body["conversation_id"] != recorded
    assert body["steps"] == [
        {"kind": "message", "text": "Teach me backprop", "answers": None},
        {"kind": "quiz", "text": None, "answers": [0, "The derivatives multiply."]},
    ]


async def test_playback_replays_stream_tools_quiz_and_grader(
    recorded: str, demo: httpx.AsyncClient
) -> None:
    cid = (await demo.post(f"/api/v1/demo/conversations/{recorded}/playback")).json()[
        "conversation_id"
    ]

    events = parse_sse(await send(demo, cid, "Teach me backprop"))

    assert (
        text_of(events) == "Let me look.Backprop applies the chain rule. Quick check:"
    )
    search = next(d for e, d in events if e == "tool_result" and d["content"])
    assert search["is_error"] is False
    pending = next(d for e, d in events if e == "quiz_pending")

    # A wrong option this time: the real answer key grades it.
    response = await demo.post(
        f"{API}/{cid}/quiz",
        json={
            "tool_use_id": pending["tool_use_id"],
            "answers": [{"option": 1}, {"text": "The derivatives multiply."}],
        },
    )
    resumed = parse_sse(response.text)
    assert any(e == "subagent_end" and d["status"] == "completed" for e, d in resumed)
    result = next(d for e, d in resumed if e == "tool_result")
    graded = result["content"]["questions"]
    assert graded[0]["correct"] is False
    assert graded[1]["correct"] is True
    assert text_of(resumed) == "Well done on both."
    assert json.dumps(graded)  # serializable


async def test_demo_mode_refuses_uploads(demo: httpx.AsyncClient) -> None:
    # Demo chunk ids would collide with the real Library's in the shared
    # namespace, so an upload must never reach the vector store.
    response = await demo.post(
        "/api/v1/sources",
        files={"file": ("notes.pdf", b"%PDF-1.4 notes", "application/pdf")},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "demo_read_only"
    assert (await demo.get("/api/v1/sources")).json() == []


KEYS = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "PINECONE_API_KEY",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
)


@pytest.fixture
def keys_exported(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every key exported in the shell, as on the author's machine. The
    autouse ``no_real_adapters`` fails the test if a real client is built.
    The PDF extractor is local (no key, no network), so it is allowed."""
    for name in KEYS:
        monkeypatch.setenv(name, "exported-key")
    monkeypatch.setattr(container_module, "build_extractor", FakeExtractor)


def test_demo_app_builds_no_real_client_with_keys_exported(
    keys_exported: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)

    container = create_demo_app().state.container

    assert container.demo is not None
    assert container.settings.openai_api_key is not None  # the keys were read


async def test_demo_mode_refuses_reindex(
    keys_exported: None, db_settings: Settings
) -> None:
    container = build_container(db_settings, demo_mode=True)
    await container.database.create_all()

    with pytest.raises(DemoReadOnlyError):
        await container.reindex.init()
    with pytest.raises(DemoReadOnlyError):
        await container.reindex.run()
    await container.database.dispose()
