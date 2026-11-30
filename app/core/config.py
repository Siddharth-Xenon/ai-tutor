"""Application settings.

Only credentials come from the environment or the gitignored ``.env`` (listed,
names only, in ``.env.example``). Every other setting is configuration and lives
here as a code default; change it in this file, or pass it to ``Settings(...)``
(tests and demo mode do). An environment variable for a non-credential name is
ignored, so a stale ``.env`` line cannot silently change behaviour.
"""

from functools import lru_cache
from typing import Any

from pydantic import BaseModel, Field, SecretStr
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

# The vector namespace that holds the User's Library (ADR-0004).
LIBRARY_NAMESPACE = "library"

# The only settings read from the environment / .env.
CREDENTIALS: frozenset[str] = frozenset(
    {
        "anthropic_api_key",
        "openai_api_key",
        "pinecone_api_key",
        "langfuse_public_key",
        "langfuse_secret_key",
    }
)


class _CredentialsOnly(PydanticBaseSettingsSource):
    """Wraps an env or dotenv source and drops every non-credential value."""

    def __init__(
        self, settings_cls: type[BaseSettings], inner: PydanticBaseSettingsSource
    ) -> None:
        super().__init__(settings_cls)
        self._inner = inner

    def get_field_value(
        self, field: FieldInfo, field_name: str
    ) -> tuple[Any, str, bool]:
        return self._inner.get_field_value(field, field_name)

    def __call__(self) -> dict[str, Any]:
        return {k: v for k, v in self._inner().items() if k in CREDENTIALS}


class ModelPrice(BaseModel):
    """USD per million tokens for one model."""

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_read: float = Field(ge=0)
    cache_write: float = Field(ge=0)


def _default_prices() -> dict[str, ModelPrice]:
    # DeepSeek: peak rates (off-peak is half), so recorded cost is an upper
    # bound. DeepSeek caches automatically and does not bill cache writes.
    # Claude: cache writes use the 5-minute TTL rate (1.25x input).
    return {
        "deepseek-v4-pro": ModelPrice(
            input=1.32, output=3.96, cache_read=0.044, cache_write=0.0
        ),
        "deepseek-flash": ModelPrice(
            input=0.30, output=1.20, cache_read=0.006, cache_write=0.0
        ),
        "claude-opus-5-5": ModelPrice(
            input=4.0, output=20.0, cache_read=0.20, cache_write=5.0
        ),
        "claude-sonnet-5-5": ModelPrice(
            input=2.0, output=10.0, cache_read=0.10, cache_write=2.5
        ),
        "claude-haiku-5-5": ModelPrice(
            input=0.10, output=0.50, cache_read=0.01, cache_write=0.125
        ),
    }


class Settings(BaseSettings):
    """All runtime configuration. Secrets are ``SecretStr`` and never logged."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # a blank line in .env means "use the default"
        extra="ignore",
    )

    # The model is reached through the Anthropic SDK. The base URL picks the
    # provider: DeepSeek's Anthropic-compatible endpoint by default (ADR-0007);
    # change it here to https://api.anthropic.com to call Claude directly. Named
    # MODEL_BASE_URL, not ANTHROPIC_BASE_URL, because Claude tooling exports
    # that one and it would silently send the DeepSeek key to Anthropic.
    anthropic_api_key: SecretStr | None = None
    model_base_url: str = "https://api.deepseek.com/anthropic"
    # Anthropic's server-side refusal fallback. DeepSeek does not support it.
    refusal_fallback: bool = False
    database_url: str = "sqlite+aiosqlite:///data/tutor.db"
    # Uploaded PDFs, stored as <sha256>.pdf.
    upload_dir: str = "data/uploads"
    upload_max_bytes: int = Field(default=50 * 1024 * 1024, gt=0)

    # Embeddings (OpenAI) and the vector index (Pinecone), ADR-0004.
    openai_api_key: SecretStr | None = None
    embedding_model: str = "text-embedding-3-small"
    pinecone_api_key: SecretStr | None = None
    pinecone_index: str = "ai-tutor"
    pinecone_cloud: str = "aws"
    pinecone_region: str = "us-east-1"
    # The namespace the Library's vectors live in. ``scripts.record_demo``
    # records into its own: a fresh fixture's Chunk ids would overwrite these.
    vector_namespace: str = LIBRARY_NAMESPACE
    # Vectors per upsert request, and how long to wait for them to be queryable.
    upsert_batch_size: int = Field(default=100, gt=0)
    visibility_timeout_s: float = Field(default=60.0, gt=0)
    # N: candidates taken from the vector index before keeping the top k.
    retrieval_top_n: int = Field(default=20, gt=0)

    # Tracing to Langfuse (ADR-0008): on when both keys are set. The base URL
    # is the project's region: jp here; cloud. (EU) or us.cloud. elsewhere.
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str = "https://jp.cloud.langfuse.com"
    # Keeps local traces apart from any other deployment's in Langfuse.
    langfuse_environment: str = "development"

    tutor_model: str = "deepseek-flash"
    tutor_effort: str = "medium"
    tutor_max_tokens: int = Field(default=64_000, gt=0)
    # Tool rounds per Tutor run; reaching it ends the turn with a notice.
    tutor_max_tool_rounds: int = Field(default=15, gt=0)
    # The Grader Subagent (ADR-0006). Defaults follow the Tutor's provider
    # (ADR-0007); Experiment 1 sets the final model.
    grader_model: str = "deepseek-v4-pro"
    grader_effort: str = "medium"
    grader_max_tokens: int = Field(default=16_000, gt=0)
    # Force the submit_grade tool. DeepSeek honours a forced tool with thinking
    # on (spike 05); Claude rejects forced tool_choice with thinking, so set
    # this false when model_base_url points at Anthropic.
    grader_force_tool: bool = True
    # Experiment 1's model-tier arm: the same Grader on a cheaper model from
    # the same provider (claude-haiku-5-5 when model_base_url is Anthropic).
    grader_cheap_model: str = "deepseek-flash"
    # The Researcher Subagent, started by the Tutor's research tool.
    researcher_model: str = "deepseek-v4-pro"
    researcher_effort: str = "low"
    researcher_max_tokens: int = Field(default=16_000, gt=0)
    # Tool rounds per Subagent run.
    subagent_max_tool_rounds: int = Field(default=8, gt=0)
    context_max_concepts: int = Field(default=50, gt=0)

    prices: dict[str, ModelPrice] = Field(default_factory=_default_prices)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Constructor kwargs win; env and .env supply credentials only."""
        return (
            init_settings,
            _CredentialsOnly(settings_cls, env_settings),
            _CredentialsOnly(settings_cls, dotenv_settings),
        )


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings, read once."""
    return Settings()
