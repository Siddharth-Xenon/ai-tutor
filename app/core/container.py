"""The one factory: wires clients, repositories and services.

The only module allowed to import ``app.clients`` (enforced by import-linter).
Tests and demo mode call ``build_container`` with their own adapters.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from anthropic import AsyncAnthropic

from app.clients.anthropic_model import AnthropicModelClient
from app.clients.pymupdf_extractor import PyMuPdfExtractor
from app.core.config import Settings
from app.core.database import Database
from app.core.ports import Extractor, ModelClient
from app.services.agent.tool import Tool, ToolRegistry
from app.services.learning.explained import ExplainedRecorder
from app.services.rag.ingestion import IngestionService
from app.services.tutor.conversations import ConversationService
from app.services.tutor.quiz import AskQuiz
from app.services.tutor.tools.mark_explained import MarkExplained
from app.services.tutor.turn import TutorTurn


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    database: Database
    model_client: ModelClient
    extractor: Extractor
    ingestion: IngestionService
    conversations: ConversationService
    tutor_turn: TutorTurn


def build_model_client(settings: Settings) -> ModelClient:
    key = settings.anthropic_api_key
    # An unset key falls through to the SDK
    # (ANTHROPIC_API_KEY in the environment, an `ant auth login` profile).
    client = AsyncAnthropic(
        api_key=key.get_secret_value() if key else None,
        base_url=settings.model_base_url,
    )
    return AnthropicModelClient(client, refusal_fallback=settings.refusal_fallback)


def build_extractor() -> Extractor:
    return PyMuPdfExtractor()


def build_container(
    settings: Settings,
    *,
    model_client: ModelClient | None = None,
    extractor: Extractor | None = None,
    extra_tools: Sequence[Tool] = (),
) -> Container:
    """``extra_tools`` are registered beside the Tutor's own (tests use it to
    probe the loop)."""
    database = Database(settings.database_url)
    model = model_client or build_model_client(settings)
    pdf = extractor or build_extractor()
    tutor_tools = ToolRegistry(
        [MarkExplained(ExplainedRecorder(database)), AskQuiz(), *extra_tools]
    )
    return Container(
        settings=settings,
        database=database,
        model_client=model,
        extractor=pdf,
        ingestion=IngestionService(database, pdf, settings.upload_dir),
        conversations=ConversationService(database),
        tutor_turn=TutorTurn(database, model, settings, tutor_tools),
    )
