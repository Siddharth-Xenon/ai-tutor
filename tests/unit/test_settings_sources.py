"""Only credentials are read from the environment; everything else is code."""

import pytest

from app.core.config import Settings


def test_env_supplies_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    settings = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "sk-test"


def test_env_cannot_override_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TUTOR_MODEL", "something-else")
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///elsewhere.db")
    settings = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert settings.tutor_model == Settings.model_fields["tutor_model"].default
    assert settings.database_url == "sqlite+aiosqlite:///data/tutor.db"


def test_constructor_still_overrides_configuration() -> None:
    settings = Settings(_env_file=None, tutor_model="x")  # pyright: ignore[reportCallIssue]
    assert settings.tutor_model == "x"
