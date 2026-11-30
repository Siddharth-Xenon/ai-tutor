"""The one factory: wires clients, repositories and services.

The only module allowed to import ``app.clients`` (enforced by import-linter).
Tests and demo mode call ``build_container`` with their own adapters.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from anthropic import AsyncAnthropic
from langfuse import Langfuse
from openai import AsyncOpenAI

from app.clients.anthropic_model import AnthropicModelClient
from app.clients.demo_library import DemoEmbedder, DemoVectorStore
from app.clients.langfuse_tracer import LangfuseTracer
from app.clients.openai_embedder import OpenAIEmbedder
from app.clients.pinecone_store import PineconeVectorStore
from app.clients.pymupdf_extractor import PyMuPdfExtractor
from app.clients.replay_model import ReplayModelClient
from app.core.config import Settings
from app.core.database import Database
from app.core.ports import Embedder, Extractor, ModelClient, Tracer, VectorStore
from app.services.agent.loop import AgentLoop
from app.services.agent.recording import Recording
from app.services.agent.replay import RecordedTool
from app.services.agent.subagent import SubagentRunner
from app.services.agent.tool import Tool, ToolRegistry
from app.services.agent.tracing import NOOP_TRACER
from app.services.learning.explained import ExplainedRecorder
from app.services.rag.indexing import LibraryIndex, ReindexService
from app.services.rag.ingestion import IngestionService
from app.services.rag.retrieval import LibrarySearch
from app.services.tutor.conversations import ConversationService
from app.services.tutor.demo import DemoService
from app.services.tutor.quiz import AskQuiz
from app.services.tutor.specs import researcher_spec, visualizer_spec
from app.services.tutor.tools.mark_explained import MarkExplained
from app.services.tutor.tools.research import Research
from app.services.tutor.tools.search_sources import SearchSources
from app.services.tutor.tools.visualize import CheckVisual, SubmitVisual, Visualize
from app.services.tutor.turn import TutorTurn


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    database: Database
    model_client: ModelClient
    extractor: Extractor
    ingestion: IngestionService
    reindex: ReindexService
    conversations: ConversationService
    tutor_turn: TutorTurn
    tracer: Tracer
    """Shut down with the app so buffered spans are exported."""
    vector_store: VectorStore
    """Closed with the app so its connections are released."""
    demo: DemoService | None = None
    """Set in demo mode only."""


def build_model_client(settings: Settings) -> ModelClient:
    key = settings.anthropic_api_key
    # An unset key falls through to the SDK
    # (ANTHROPIC_API_KEY in the environment, an `ant auth login` profile).
    client = AsyncAnthropic(
        api_key=key.get_secret_value() if key else None,
        base_url=settings.model_base_url,
    )
    return AnthropicModelClient(client, refusal_fallback=settings.refusal_fallback)


def build_tracer(settings: Settings) -> Tracer:
    """Langfuse when both keys are set, else the no-op tracer (ADR-0008)."""
    public, secret = settings.langfuse_public_key, settings.langfuse_secret_key
    if public is None or secret is None:
        return NOOP_TRACER
    return LangfuseTracer(
        Langfuse(
            public_key=public.get_secret_value(),
            secret_key=secret.get_secret_value(),
            base_url=settings.langfuse_base_url,
            environment=settings.langfuse_environment,
        )
    )


def build_replay_model_client(
    recording: Recording | Callable[[], Awaitable[Recording]],
    *,
    delay_s: float = 0.02,
) -> ModelClient:
    """Demo mode's ``ModelClient``: streams recorded responses."""
    if isinstance(recording, Recording):
        fixed = recording

        async def load() -> Recording:
            return fixed

        return ReplayModelClient(load, delay_s=delay_s)
    return ReplayModelClient(recording, delay_s=delay_s)


def build_extractor() -> Extractor:
    return PyMuPdfExtractor()


def build_embedder(settings: Settings) -> Embedder:
    # Without a key the adapter is still built; ingestion then fails with a
    # readable reason instead of the app failing to start.
    key = settings.openai_api_key
    client = AsyncOpenAI(api_key=key.get_secret_value()) if key else None
    return OpenAIEmbedder(client, settings.embedding_model)


def build_vector_store(settings: Settings) -> VectorStore:
    key = settings.pinecone_api_key
    return PineconeVectorStore(
        key.get_secret_value() if key else None,
        settings.pinecone_index,
        cloud=settings.pinecone_cloud,
        region=settings.pinecone_region,
    )


def build_container(
    settings: Settings,
    *,
    model_client: ModelClient | None = None,
    extractor: Extractor | None = None,
    embedder: Embedder | None = None,
    vector_store: VectorStore | None = None,
    tracer: Tracer | None = None,
    extra_tools: Sequence[Tool] = (),
    demo_mode: bool = False,
    replay_delay_s: float = 0.02,
) -> Container:
    """``extra_tools`` are registered beside the Tutor's own (tests use it to
    probe the loop). ``demo_mode``: the database is the recording; the replay
    ``ModelClient`` and recorded tool results stand in, so no key is needed
    and no model, embedder or vector store is called, and nothing is traced.
    The embedder and vector store default to stand-ins that refuse every call
    (``DemoReadOnlyError``), so demo mode never builds the real ones.
    ``tracer`` defaults to Langfuse when its keys are set."""
    database = Database(settings.database_url)
    demo = DemoService(database) if demo_mode else None
    if model_client is None and demo is not None:
        model_client = build_replay_model_client(demo.recording, delay_s=replay_delay_s)
    model = model_client or build_model_client(settings)
    if tracer is None:
        tracer = NOOP_TRACER if demo is not None else build_tracer(settings)
    pdf = extractor or build_extractor()
    if demo is not None:
        # Never the real index, even with keys exported: demo chunk ids
        # would overwrite real vectors in the shared namespace.
        vector_store = vector_store or DemoVectorStore()
        embedder = embedder or DemoEmbedder()
    store = vector_store or build_vector_store(settings)
    vectorizer = embedder or build_embedder(settings)
    library = LibraryIndex(
        vectorizer,
        store,
        embedding_model=settings.embedding_model,
        batch_size=settings.upsert_batch_size,
        visibility_timeout_s=settings.visibility_timeout_s,
    )
    search: Tool = SearchSources(
        LibrarySearch(database, vectorizer, store, top_n=settings.retrieval_top_n)
    )
    if demo is not None:
        # Playback: the stored result for the same query, nothing searched.
        search = RecordedTool(search, demo.recording)
    subagents = SubagentRunner(AgentLoop(model, settings.prices, tracer))
    research = Research(subagents, researcher_spec(settings, ToolRegistry([search])))
    visualize = Visualize(
        subagents,
        visualizer_spec(settings, ToolRegistry([CheckVisual(), SubmitVisual()])),
    )
    tutor_tools = ToolRegistry(
        [
            MarkExplained(ExplainedRecorder(database)),
            search,
            research,
            visualize,
            AskQuiz(),
            *extra_tools,
        ]
    )
    ingestion = IngestionService(database, pdf, library, settings.upload_dir)
    return Container(
        settings=settings,
        database=database,
        model_client=model,
        extractor=pdf,
        ingestion=ingestion,
        reindex=ReindexService(
            database, store, library, rechunk=ingestion.rechunk_outdated
        ),
        conversations=ConversationService(database),
        tutor_turn=TutorTurn(database, model, settings, tutor_tools, tracer),
        tracer=tracer,
        vector_store=store,
        demo=demo,
    )
