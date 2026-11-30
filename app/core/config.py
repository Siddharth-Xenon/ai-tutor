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
    # Cache writes use the 5-minute TTL rate (1.25x input).
    return {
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
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    anthropic_api_key: SecretStr | None = None
    database_url: str = "sqlite+aiosqlite:///data/tutor.db"

    tutor_model: str = "claude-opus-5-5"
    tutor_effort: str = "medium"
    tutor_max_tokens: int = Field(default=64_000, gt=0)

    prices: dict[str, ModelPrice] = Field(default_factory=_default_prices)


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings, read once."""
    return Settings()
