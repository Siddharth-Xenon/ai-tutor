"""Recording fake ``Tracer``: keeps every span as a tree to assert on."""

from dataclasses import dataclass, field
from typing import Any

from app.core.ports import GenerationFacts, Span, SpanKind


@dataclass(slots=True)
class RecordedSpan:
    name: str
    kind: SpanKind
    input: Any = None
    metadata: dict[str, Any] | None = None
    model: str | None = None
    session_id: str | None = None
    output: Any = None
    error: str | None = None
    generation: GenerationFacts | None = None
    end_metadata: dict[str, Any] | None = None
    ends: int = 0
    children: list[RecordedSpan] = field(default_factory=list["RecordedSpan"])

    def child(
        self,
        name: str,
        kind: SpanKind,
        *,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Span:
        span = RecordedSpan(name, kind, input, metadata, model, self.session_id)
        self.children.append(span)
        return span

    def end(
        self,
        *,
        output: Any = None,
        error: str | None = None,
        generation: GenerationFacts | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.ends += 1
        self.output = output
        self.error = error
        self.generation = generation
        self.end_metadata = metadata

    def walk(self) -> list[RecordedSpan]:
        """This span and every descendant, depth first."""
        return [self, *(d for c in self.children for d in c.walk())]

    def names(self) -> list[tuple[str, SpanKind]]:
        return [(c.name, c.kind) for c in self.children]


class RecordingTracer:
    def __init__(self) -> None:
        self.traces: list[RecordedSpan] = []
        self.shut_down = False

    def trace(
        self,
        name: str,
        *,
        kind: SpanKind = "span",
        session_id: str | None = None,
        input: Any = None,
    ) -> Span:
        span = RecordedSpan(name, kind, input, session_id=session_id)
        self.traces.append(span)
        return span

    def shutdown(self) -> None:
        self.shut_down = True
