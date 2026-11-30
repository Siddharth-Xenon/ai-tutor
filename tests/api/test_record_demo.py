"""Seam 1: ``scripts/record_demo.py`` records its Conversations through the
real app, here with a fake at every port and a scripted model, and demo mode
plays each one back from the database it wrote. The recording's vectors stay
in a namespace of their own, never the User's Library."""

from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import LIBRARY_NAMESPACE, Settings
from app.core.container import build_container
from app.main import create_app
from scripts.record_demo import (
    RECORDING_NAMESPACE,
    TURNS,
    record,
    running,
    wait_until_ingested,
)
from tests.api.conftest import fake_container, parse_sse, send
from tests.fakes.extractor import FakeExtractor, fake_document
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall
from tests.fakes.vectors import FakeEmbedder, FakeVectorStore

API = "/api/v1/conversations"

LECTURE = fake_document(["# Gradients\n\nA gradient points uphill."])
QUIZ = {
    "concept": "Chain rule",
    "questions": [
        {
            "prompt": "d/dx sin(2x)?",
            "options": ["2cos(2x)", "cos(2x)"],
            "correct_index": 0,
        },
        {
            "prompt": "Why?",
            "options": ["Outer times inner", "Sum rule"],
            "correct_index": 0,
            "allow_free_text": True,
            "reference_answer": "Multiply the outer derivative by the inner one.",
        },
    ],
}
VERDICT = {"correct": True, "feedback": "Right: they multiply."}

# The last Tutor text of each recorded Conversation, in TURNS order.
FINAL_TEXTS = [
    "Gradient descent steps downhill.",
    "Your Source says a gradient points uphill.",
    "Transformers weigh tokens by attention.",
    "Well done on both.",
]


def scripted_session() -> ScriptedModelClient:
    """The model's side of the four TURNS: plain, search_sources, research
    (one Researcher run), and a Quiz whose free-text answer one Grader run
    grades."""
    return ScriptedModelClient(
        [
            ScriptedReply(FINAL_TEXTS[0]),
            ScriptedReply(
                "Let me look.",
                tool_calls=[ToolCall("search_sources", {"query": "main topic"})],
            ),
            ScriptedReply(FINAL_TEXTS[1]),
            ScriptedReply(
                "",
                tool_calls=[
                    ToolCall(
                        "research", {"question": "How do transformers use attention?"}
                    )
                ],
            ),
            ScriptedReply("Attention weighs each token against the others."),
            ScriptedReply(FINAL_TEXTS[2]),
            ScriptedReply(
                "The chain rule multiplies. Quick check:",
                tool_calls=[ToolCall("ask_quiz", QUIZ)],
            ),
            ScriptedReply("", tool_calls=[ToolCall("submit_grade", VERDICT)]),
            ScriptedReply(FINAL_TEXTS[3]),
        ]
    )


@pytest.fixture
def db_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'fixture.db'}",
        upload_dir=str(tmp_path / "uploads"),
        vector_namespace=RECORDING_NAMESPACE,
    )


def text_of(events: list[tuple[str, dict[str, Any]]]) -> str:
    return "".join(d["text"] for e, d in events if e == "text_delta")


async def test_recording_writes_every_turn_and_demo_mode_replays_it(
    db_settings: Settings,
) -> None:
    model = scripted_session()
    store = FakeVectorStore()
    # The User's real Library: the fresh fixture's Chunk ids start at 1 too.
    real = {"1": ([1.0] + [0.0] * 1535, {"chunk_id": "1", "source_id": "mine"})}
    store.namespaces[LIBRARY_NAMESPACE] = dict(real)

    await record(
        fake_container(db_settings, model=model, store=store), "l.pdf", LECTURE
    )

    assert len(model.requests) == 9  # every scripted reply was used
    assert store.closed
    # Indexed, searched and emptied in its own namespace; the Library untouched.
    assert {ns for _, ns in store.calls} == {RECORDING_NAMESPACE}
    assert ("upsert", RECORDING_NAMESPACE) in store.calls
    assert ("query", RECORDING_NAMESPACE) in store.calls
    assert store.namespaces[RECORDING_NAMESPACE] == {}
    assert store.namespaces[LIBRARY_NAMESPACE] == real

    demo = build_container(
        db_settings,
        demo_mode=True,
        replay_delay_s=0,
        extractor=FakeExtractor(),
        embedder=FakeEmbedder(),
        vector_store=FakeVectorStore(),
    )
    transport = httpx.ASGITransport(app=create_app(demo))
    async with httpx.AsyncClient(transport=transport, base_url="http://demo") as c:
        listed = (await c.get(API)).json()
        assert len(listed) == len(TURNS)
        by_text: dict[str, str] = {}
        for conversation in listed:
            body = (await c.get(f"{API}/{conversation['id']}")).json()
            assert body["pending_quiz"] is None  # the Quiz was answered
            first = body["messages"][0]["content"][0]["text"]
            by_text[first] = conversation["id"]
        agents = [
            run["agent"]
            for cid in by_text.values()
            for run in (await c.get(f"{API}/{cid}")).json()["agent_runs"]
        ]
        assert sorted(agents) == ["grader", "researcher"]

        # Each recorded first message replays its own reply.
        for text, final in zip(TURNS, FINAL_TEXTS, strict=True):
            played = await c.post(
                f"/api/v1/demo/conversations/{by_text[text]}/playback"
            )
            cid = played.json()["conversation_id"]
            events = parse_sse(await send(c, cid, text))
            if text == TURNS[-1]:
                assert events[-1][0] == "quiz_pending"
            else:
                assert text_of(events).endswith(final)
    await demo.database.dispose()


async def test_recording_refuses_repeated_first_messages_before_any_call(
    db_settings: Settings,
) -> None:
    # Playback keys a run's first reply by its first User message, so two
    # Conversations opening the same way would replay the same reply.
    model = ScriptedModelClient()

    with pytest.raises(ValueError, match="distinct"):
        await record(
            fake_container(db_settings, model=model),
            "l.pdf",
            LECTURE,
            turns=["Hello.", "Hello."],
        )

    assert model.requests == []


async def test_recording_refuses_the_library_namespace_before_any_call(
    db_settings: Settings,
) -> None:
    # Recording into the Library would overwrite the User's vectors that share
    # the fresh fixture's Chunk ids.
    model = ScriptedModelClient()
    store = FakeVectorStore()
    settings = db_settings.model_copy(update={"vector_namespace": LIBRARY_NAMESPACE})

    with pytest.raises(ValueError, match="namespace"):
        await record(
            fake_container(settings, model=model, store=store), "l.pdf", LECTURE
        )

    assert model.requests == []
    assert store.calls == []


async def test_waiting_for_a_source_the_library_lacks_fails_clearly(
    db_settings: Settings,
) -> None:
    app = create_app(fake_container(db_settings))
    transport = httpx.ASGITransport(app=app)
    async with (
        running(app),
        httpx.AsyncClient(transport=transport, base_url="http://record") as client,
    ):
        with pytest.raises(RuntimeError, match="not in the Library"):
            await wait_until_ingested(client, "no-such-source")
