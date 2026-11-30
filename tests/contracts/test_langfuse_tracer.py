"""The Langfuse ``Tracer`` adapter, checked on the spans it really exports.

An in-memory exporter stands in for the network, so this runs offline with
dummy keys; what it checks is what Langfuse would receive.
"""

import json
import uuid
from collections.abc import Iterator

import pytest
from langfuse import Langfuse
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import SpanContext

from app.clients.langfuse_tracer import LangfuseTracer
from app.core.ports import GenerationFacts

SESSION = "conv-123"


@pytest.fixture
def exported() -> Iterator[tuple[LangfuseTracer, InMemorySpanExporter]]:
    exporter = InMemorySpanExporter()
    # Langfuse keeps one client per public key: a fresh key per test keeps
    # each test's exporter its own.
    client = Langfuse(
        public_key=f"pk-lf-{uuid.uuid4().hex}",
        secret_key="sk-lf-test",
        base_url="http://localhost:9",
        environment="test",
        span_exporter=exporter,
    )
    yield LangfuseTracer(client), exporter
    client.shutdown()


def _record_turn(tracer: LangfuseTracer) -> None:
    root = tracer.trace("tutor-turn", session_id=SESSION, input="What is a closure?")
    agent = root.child("tutor", "agent", metadata={"effort": "medium"})
    generation = agent.child(
        "generate-response",
        "generation",
        input=[{"role": "user", "content": "What is a closure?"}],
        model="deepseek-flash",
    )
    generation.end(
        output=[{"type": "text", "text": "A function plus its scope."}],
        generation=GenerationFacts(
            model="deepseek-flash",
            usage={
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_input_tokens": 50,
                "cache_creation_input_tokens": 0,
            },
            cost_usd=0.0012,
            time_to_first_token_ms=300,
            stop_reason="end_turn",
        ),
    )
    lookup = agent.child("search_sources", "retriever", input={"query": "closure"})
    lookup.end(error="The tool failed.")
    agent.end(output={"ended": "end_turn"})
    root.end(output={"text": "A function plus its scope."})


def _by_name(spans: tuple[ReadableSpan, ...]) -> dict[str, ReadableSpan]:
    return {span.name: span for span in spans}


def _ctx(span: ReadableSpan) -> SpanContext:
    assert span.context is not None
    return span.context


def _attr(span: ReadableSpan, key: str) -> object:
    assert span.attributes is not None
    return span.attributes.get(key)


def test_spans_nest_by_handle_and_carry_types(
    exported: tuple[LangfuseTracer, InMemorySpanExporter],
) -> None:
    tracer, exporter = exported
    _record_turn(tracer)
    tracer.shutdown()

    spans = _by_name(exporter.get_finished_spans())
    assert set(spans) == {"tutor-turn", "tutor", "generate-response", "search_sources"}
    root, agent = spans["tutor-turn"], spans["tutor"]
    assert root.parent is None
    assert agent.parent is not None
    assert agent.parent.span_id == _ctx(root).span_id
    for name in ("generate-response", "search_sources"):
        parent = spans[name].parent
        assert parent is not None
        assert parent.span_id == _ctx(agent).span_id
    assert len({_ctx(s).trace_id for s in spans.values()}) == 1

    kinds = {n: _attr(s, "langfuse.observation.type") for n, s in spans.items()}
    assert kinds == {
        "tutor-turn": "span",
        "tutor": "agent",
        "generate-response": "generation",
        "search_sources": "retriever",
    }


def test_every_span_carries_the_session_trace_name_and_environment(
    exported: tuple[LangfuseTracer, InMemorySpanExporter],
) -> None:
    tracer, exporter = exported
    _record_turn(tracer)
    tracer.shutdown()

    for span in exporter.get_finished_spans():
        assert _attr(span, "session.id") == SESSION, span.name
        assert _attr(span, "langfuse.trace.name") == "tutor-turn", span.name
        assert _attr(span, "langfuse.environment") == "test", span.name


def test_generation_records_model_usage_cost_and_first_token_time(
    exported: tuple[LangfuseTracer, InMemorySpanExporter],
) -> None:
    tracer, exporter = exported
    _record_turn(tracer)
    tracer.shutdown()

    generation = _by_name(exporter.get_finished_spans())["generate-response"]
    assert _attr(generation, "langfuse.observation.model.name") == "deepseek-flash"
    usage = json.loads(str(_attr(generation, "langfuse.observation.usage_details")))
    assert usage == {
        "input": 100,
        "output": 20,
        "cache_read_input_tokens": 50,
        "cache_creation_input_tokens": 0,
    }
    cost = json.loads(str(_attr(generation, "langfuse.observation.cost_details")))
    assert cost == {"total": 0.0012}
    assert _attr(generation, "langfuse.observation.completion_start_time")


def test_an_error_marks_the_span_failed(
    exported: tuple[LangfuseTracer, InMemorySpanExporter],
) -> None:
    tracer, exporter = exported
    _record_turn(tracer)
    tracer.shutdown()

    lookup = _by_name(exporter.get_finished_spans())["search_sources"]
    assert _attr(lookup, "langfuse.observation.level") == "ERROR"
    assert _attr(lookup, "langfuse.observation.status_message") == "The tool failed."


def test_a_broken_client_never_raises() -> None:
    class Broken:
        def start_observation(self, **_: object) -> object:
            raise RuntimeError("exporter down")

    tracer = LangfuseTracer(Broken())  # pyright: ignore[reportArgumentType]
    span = tracer.trace("tutor-turn", session_id=SESSION)
    span.child("tutor", "agent").end(error="x")
    span.end()


def test_a_failed_flush_on_shutdown_never_raises() -> None:
    class Unreachable:
        def shutdown(self) -> None:
            raise ConnectionError("langfuse is down")

    tracer = LangfuseTracer(Unreachable())  # pyright: ignore[reportArgumentType]

    tracer.shutdown()
