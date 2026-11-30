"""The six ports: the only way the application core talks to the outside world.

Each port has one production adapter in ``app/clients/`` and one fake in
``tests/fakes/``, except ``Reranker``, which has neither yet. Only
``core/container.py`` chooses which one is used.
"""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

type ContentBlock = dict[str, Any]
"""One Messages API content block, exactly as the API produced it (ADR-0002)."""

type ApiMessage = dict[str, Any]
"""One Messages API message: ``{"role": ..., "content": [ContentBlock, ...]}``."""


# ---------------------------------------------------------------------------
# ModelClient
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ModelRequest:
    """Everything an adapter needs for one streamed Messages API request.

    The adapter owns the request options every agent shares (adaptive thinking
    with summarized display, the refusal fallback, caching on ``system``).
    """

    model: str
    effort: str
    system: str
    messages: Sequence[ApiMessage]
    max_tokens: int
    tools: Sequence[dict[str, Any]] = ()
    """Tool definitions, sent as given."""
    tool_choice: dict[str, Any] | None = None
    """Sent as given when set. Only Subagents that answer through a final tool
    force it (spike 05: DeepSeek honours a forced tool with thinking on)."""


@dataclass(frozen=True, slots=True)
class TextDelta:
    """A fragment of visible reply text, in stream order."""

    text: str


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """The complete response. Always the last item a stream yields.

    ``usage`` always holds ``input_tokens``, ``output_tokens``,
    ``cache_read_input_tokens`` and ``cache_creation_input_tokens`` as ints.
    """

    model: str
    content: list[ContentBlock]
    stop_reason: str | None
    usage: dict[str, int] = field(default_factory=dict[str, int])


type ModelStreamEvent = TextDelta | ModelResponse


class ModelClient(Protocol):
    """A thin wrapper over the streaming Messages API.

    Contract (``tests/contracts/test_model_client.py``): ``stream`` yields any
    number of ``TextDelta`` and then exactly one ``ModelResponse``, whose text
    blocks joined equal the deltas joined. Failures raise; nothing is yielded
    after an exception.
    """

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]: ...


# ---------------------------------------------------------------------------
# RAG ports. Declared now so the container has its final shape; their
# adapters arrive with the RAG tickets.
# ---------------------------------------------------------------------------
class Embedder(Protocol):
    """Turns text into dense 1536-dimension vectors, one per text, in order.

    Network failures raise ``EmbeddingError``.
    """

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


@dataclass(frozen=True, slots=True)
class VectorMatch:
    """One vector-store hit."""

    id: str
    score: float
    metadata: dict[str, Any]


class VectorStore(Protocol):
    """Stores and queries vectors by namespace (the Library is ``library``).

    Contract (``tests/contracts/test_vectors.py``): ``ensure_index`` is safe to
    rerun; reads may lag writes (eventual consistency); reading or deleting in
    an empty namespace is not an error. Network failures raise
    ``VectorStoreError``.
    """

    async def ensure_index(self) -> None:
        """Create the index if it does not exist yet."""
        ...

    async def upsert(
        self,
        namespace: str,
        items: Sequence[tuple[str, list[float], dict[str, Any]]],
    ) -> None: ...

    async def query(
        self, namespace: str, vector: list[float], top_k: int
    ) -> list[VectorMatch]: ...

    async def fetch(
        self, namespace: str, ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        """Metadata of those ``ids`` that are visible, keyed by id."""
        ...

    async def list_ids(self, namespace: str) -> list[str]: ...

    async def delete(self, namespace: str, ids: Sequence[str]) -> None: ...

    async def close(self) -> None:
        """Release open connections; the app's shutdown calls it once."""
        ...


@dataclass(frozen=True, slots=True)
class RankedDocument:
    """One reranked document: its index in the input and its score."""

    index: int
    score: float


class Reranker(Protocol):
    """Reorders candidate passages by relevance to a query."""

    async def rerank(
        self, query: str, documents: Sequence[str], top_n: int
    ) -> list[RankedDocument]: ...


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    """The text of one PDF page (1-based ``number``)."""

    number: int
    text: str


class Extractor(Protocol):
    """Pulls text out of an uploaded file."""

    async def extract(self, path: str) -> list[ExtractedPage]: ...


# ---------------------------------------------------------------------------
# Tracer (ADR-0008). Optional: with tracing off the container passes the
# no-op tracer from ``app.services.agent.tracing``.
# ---------------------------------------------------------------------------
type SpanKind = Literal["span", "agent", "tool", "retriever", "generation"]
"""Langfuse observation types: give each step its most specific one."""


@dataclass(frozen=True, slots=True)
class GenerationFacts:
    """What one model request cost and how long the User waited.

    The app's own figures (``app.services.agent.usage``) are sent as they are,
    so the tracing backend shows the same cost as the database even for models
    it has no price for (DeepSeek through the Anthropic API, ADR-0007).
    """

    model: str
    usage: dict[str, int]
    cost_usd: float | None
    time_to_first_token_ms: int
    stop_reason: str | None


class Span(Protocol):
    """One open observation. Parents are explicit handles, never ambient
    context: agent runs are async generators, and a context set in one would
    leak across its ``yield``s into the consumer.

    Every method is synchronous and must not block or raise: adapters buffer
    and export in the background, and a tracing failure never fails a turn.
    """

    def child(
        self,
        name: str,
        kind: SpanKind,
        *,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Span: ...

    def end(
        self,
        *,
        output: Any = None,
        error: str | None = None,
        generation: GenerationFacts | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Close the span. ``error`` marks it failed; ``generation`` records
        a model request's facts; ``metadata`` adds to what it started with.
        Call exactly once."""
        ...


class NoopSpan:
    """A span that records nothing: tracing off, or an adapter that failed to
    start one (tracing never fails a turn)."""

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


NOOP_SPAN: Span = NoopSpan()


class Tracer(Protocol):
    """Starts traces: one per Tutor turn, or per agent run with no parent."""

    def trace(
        self,
        name: str,
        *,
        kind: SpanKind = "span",
        session_id: str | None = None,
        input: Any = None,
    ) -> Span:
        """The root span of a new trace. ``session_id`` groups traces (the
        Conversation id groups every turn of one Conversation)."""
        ...

    def shutdown(self) -> None:
        """Export everything buffered. Blocks: call it off the event loop."""
        ...
