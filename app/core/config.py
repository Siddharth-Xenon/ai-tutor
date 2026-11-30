"""Application settings, read from the environment and a gitignored ``.env``.

Every name here is listed (names only) in ``.env.example``. Nested values such
as ``PRICES`` are given as JSON.
"""

from functools import lru_cache

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    # set it to https://api.anthropic.com to call Claude directly. Named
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
    # Vectors per upsert request, and how long to wait for them to be queryable.
    upsert_batch_size: int = Field(default=100, gt=0)
    visibility_timeout_s: float = Field(default=60.0, gt=0)

    tutor_model: str = "deepseek-v4-pro"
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
    # this false when MODEL_BASE_URL points at Anthropic.
    grader_force_tool: bool = True
    # The Researcher Subagent, started by the Tutor's research tool.
    researcher_model: str = "deepseek-v4-pro"
    researcher_effort: str = "low"
    researcher_max_tokens: int = Field(default=16_000, gt=0)
    # Tool rounds per Subagent run.
    subagent_max_tool_rounds: int = Field(default=8, gt=0)
    context_max_concepts: int = Field(default=50, gt=0)

    prices: dict[str, ModelPrice] = Field(default_factory=_default_prices)


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings, read once."""
    return Settings()
