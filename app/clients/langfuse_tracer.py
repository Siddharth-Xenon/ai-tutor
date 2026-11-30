"""Tracer on Langfuse (ADR-0008).

Langfuse's SDK is built on OpenTelemetry and normally parents spans through
ambient context. Agent runs here are async generators, where ambient context
leaks across ``yield``s, so every span is started from its parent's handle
(``start_observation`` on the parent) instead. Trace-level attributes (trace
name, session) are propagated around each start, so every observation carries
them and Langfuse's session filters see the whole trace.

Exporting happens on the SDK's background thread; ``shutdown`` flushes it.
"""

import logging
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from langfuse import Langfuse, propagate_attributes

from app.core.ports import GenerationFacts, Span, SpanKind

logger = logging.getLogger(__name__)

# The Messages API usage keys, renamed to Langfuse's input/output where
# Langfuse has a name. ``input_tokens`` excludes cached tokens, so the four
# add up to the total.
_USAGE_KEYS = {
    "input_tokens": "input",
    "output_tokens": "output",
    "cache_read_input_tokens": "cache_read_input_tokens",
    "cache_creation_input_tokens": "cache_creation_input_tokens",
}


class _TraceAttributes:
    def __init__(self, name: str, session_id: str | None) -> None:
        self.name = name
        self.session_id = session_id

    @contextmanager
    def propagated(self) -> Generator[None]:
        if self.session_id is None:
            with propagate_attributes(trace_name=self.name):
                yield
        else:
            with propagate_attributes(trace_name=self.name, session_id=self.session_id):
                yield


class LangfuseSpan:
    def __init__(self, observation: Any, trace: _TraceAttributes) -> None:
        self._observation = observation
        self._trace = trace
        self._started = datetime.now(UTC)

    def child(
        self,
        name: str,
        kind: SpanKind,
        *,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Span:
        try:
            with self._trace.propagated():
                observation = self._observation.start_observation(
                    name=name,
                    as_type=kind,
                    input=input,
                    metadata=metadata,
                    model=model,
                )
        except Exception:
            logger.exception("Could not start span %s", name)
            return _DEAD
        return LangfuseSpan(observation, self._trace)

    def end(
        self,
        *,
        output: Any = None,
        error: str | None = None,
        generation: GenerationFacts | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        try:
            if generation is not None:
                self._observation.update(
                    model=generation.model,
                    usage_details={
                        _USAGE_KEYS[k]: v
                        for k, v in generation.usage.items()
                        if k in _USAGE_KEYS
                    },
                    cost_details=(
                        None
                        if generation.cost_usd is None
                        else {"total": generation.cost_usd}
                    ),
                    completion_start_time=self._started
                    + timedelta(milliseconds=generation.time_to_first_token_ms),
                    metadata={"stop_reason": generation.stop_reason},
                )
            if error is None:
                self._observation.update(output=output, metadata=metadata)
            else:
                self._observation.update(
                    output=output,
                    metadata=metadata,
                    level="ERROR",
                    status_message=error,
                )
            self._observation.end()
        except Exception:
            logger.exception("Could not end a span")


class _DeadSpan:
    """Stands in when Langfuse failed to start a span: tracing never fails a
    turn."""

    def child(
        self,
        name: str,
        kind: SpanKind,
        *,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Span:
        return self

    def end(
        self,
        *,
        output: Any = None,
        error: str | None = None,
        generation: GenerationFacts | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return None


_DEAD: Span = _DeadSpan()


class LangfuseTracer:
    def __init__(self, client: Langfuse) -> None:
        self._client = client

    def trace(
        self,
        name: str,
        *,
        kind: SpanKind = "span",
        session_id: str | None = None,
        input: Any = None,
    ) -> Span:
        attributes = _TraceAttributes(name, session_id)
        try:
            with attributes.propagated():
                observation = self._client.start_observation(
                    name=name, as_type=kind, input=input
                )
        except Exception:
            logger.exception("Could not start trace %s", name)
            return _DEAD
        return LangfuseSpan(observation, attributes)

    def shutdown(self) -> None:
        try:
            self._client.shutdown()
        except Exception:
            logger.exception("Could not flush traces on shutdown")
