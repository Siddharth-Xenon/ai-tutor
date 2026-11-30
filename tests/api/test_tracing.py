"""Seam 1: each Tutor turn is one trace in its Conversation's session (ADR-0008).

The recording tracer stands in for Langfuse; the adapter itself is checked
in ``tests/contracts/test_langfuse_tracer.py``.
"""

import httpx
import pytest

from app.core.config import Settings
from app.core.container import build_container, build_tracer
from app.main import create_app
from app.services.agent.loop import MODEL_FAILED
from app.services.agent.tracing import NOOP_TRACER
from tests.api.conftest import send
from tests.api.test_researcher import (
    library_results as library_results,  # a fixture, used by name
)
from tests.api.test_researcher import (
    research,
    researcher_replies,
)
from tests.fakes.model import DEFAULT_USAGE, ScriptedModelClient, ScriptedReply
from tests.fakes.model import ToolCall as ScriptedCall
from tests.fakes.tracer import RecordedSpan, RecordingTracer

API = "/api/v1/conversations"
GENERATION = ("generate-response", "generation")


async def converse(client: httpx.AsyncClient, text: str) -> str:
    cid = (await client.post(API)).json()["id"]
    await send(client, cid, text)
    return cid


def only_trace(tracer: RecordingTracer) -> RecordedSpan:
    assert len(tracer.traces) == 1
    return tracer.traces[0]


async def test_a_turn_is_one_trace_with_the_message_in_and_the_reply_out(
    client: httpx.AsyncClient,
    model: ScriptedModelClient,
    tracer: RecordingTracer,
    settings: Settings,
) -> None:
    model.script(ScriptedReply("A closure keeps its scope."))

    cid = await converse(client, "What is a closure?")

    root = only_trace(tracer)
    assert (root.name, root.session_id) == ("tutor-turn", cid)
    assert root.input == "What is a closure?"
    assert root.output == "A closure keeps its scope."
    assert root.end_metadata == {"ended": "end_turn"}
    assert root.error is None
    assert root.names() == [("tutor", "agent")]
    [generation] = root.children[0].children
    assert (generation.name, generation.kind) == GENERATION
    assert all(span.ends == 1 for span in root.walk())


async def test_a_generation_holds_what_the_model_saw_and_what_it_cost(
    client: httpx.AsyncClient,
    model: ScriptedModelClient,
    tracer: RecordingTracer,
    settings: Settings,
) -> None:
    model.script(ScriptedReply("Hi."))

    await converse(client, "Hello")

    [generation] = only_trace(tracer).children[0].children
    request = model.requests[0]
    assert generation.model == settings.tutor_model
    # Role-labelled, system prompt first, then exactly the messages sent.
    assert generation.input == [
        {"role": "system", "content": request.system},
        *request.messages,
    ]
    # Thinking is part of the output, so each decision can be read back.
    assert generation.output[0]["type"] == "thinking"
    facts = generation.generation
    assert facts is not None
    assert facts.usage == DEFAULT_USAGE
    assert facts.cost_usd is not None
    assert facts.cost_usd > 0
    assert facts.stop_reason == "end_turn"


async def test_a_tool_call_is_a_sibling_of_the_generation_that_requested_it(
    client: httpx.AsyncClient, model: ScriptedModelClient, tracer: RecordingTracer
) -> None:
    # Empty query: invalid input, so the call fails without a Library.
    model.script(
        ScriptedReply(
            "Let me check.",
            tool_calls=[ScriptedCall("search_sources", {"query": ""})],
        ),
        ScriptedReply("Nothing found."),
    )

    await converse(client, "Find closures in my notes")

    agent = only_trace(tracer).children[0]
    assert agent.names() == [
        GENERATION,
        ("search_sources", "retriever"),
        GENERATION,
    ]
    lookup = agent.children[1]
    assert lookup.input == {"query": ""}
    assert lookup.metadata is not None
    assert lookup.metadata["tool_use_id"]
    assert lookup.error  # the failed call is marked, the turn is not
    assert only_trace(tracer).error is None
    # The reply is everything the User read, not only the last request's text.
    assert only_trace(tracer).output == "Let me check.\n\nNothing found."


@pytest.mark.usefixtures("library_results")
async def test_the_researcher_is_an_agent_beside_the_tutors_generations(
    client: httpx.AsyncClient, model: ScriptedModelClient, tracer: RecordingTracer
) -> None:
    model.script(
        ScriptedReply("Let me look.", tool_calls=[research("How do closures work?")]),
        *researcher_replies(),
        ScriptedReply("Here is what I found."),
    )

    await converse(client, "Explain closures in depth")

    tutor = only_trace(tracer).children[0]
    # No "research" tool span: the Researcher's agent observation stands in.
    assert tutor.names() == [GENERATION, ("researcher", "agent"), GENERATION]
    researcher = tutor.children[1]
    assert researcher.names() == [
        GENERATION,
        ("search_sources", "retriever"),
        GENERATION,
    ]
    assert researcher.end_metadata == {"ended": "end_turn"}


async def test_a_failed_model_request_marks_the_generation_and_the_turn(
    client: httpx.AsyncClient, model: ScriptedModelClient, tracer: RecordingTracer
) -> None:
    model.script(ScriptedReply("", error=RuntimeError("upstream 529")))

    await converse(client, "Hello")

    root = only_trace(tracer)
    [generation] = root.children[0].children
    assert generation.error == "RuntimeError: upstream 529"
    assert root.children[0].error == MODEL_FAILED
    assert root.error == MODEL_FAILED
    assert all(span.ends == 1 for span in root.walk())


async def test_turns_of_one_conversation_share_its_session(
    client: httpx.AsyncClient, model: ScriptedModelClient, tracer: RecordingTracer
) -> None:
    model.script(ScriptedReply("One."), ScriptedReply("Two."))
    cid = (await client.post(API)).json()["id"]

    await send(client, cid, "first")
    await send(client, cid, "second")

    assert [t.session_id for t in tracer.traces] == [cid, cid]
    assert [t.input for t in tracer.traces] == ["first", "second"]


async def test_app_shutdown_flushes_the_tracer(settings: Settings) -> None:
    tracer = RecordingTracer()
    container = build_container(
        settings, model_client=ScriptedModelClient(), tracer=tracer
    )
    app = create_app(container)

    async with app.router.lifespan_context(app):
        assert not tracer.shut_down

    assert tracer.shut_down


def test_tracing_is_off_without_both_keys() -> None:
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        langfuse_public_key=None,
        langfuse_secret_key=None,
    )
    assert build_tracer(settings) is NOOP_TRACER
    half = settings.model_copy(update={"langfuse_public_key": "pk-lf-x"})
    assert build_tracer(half) is NOOP_TRACER
