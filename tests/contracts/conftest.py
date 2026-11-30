"""Seam 2 helpers: the same contract runs against fakes and real adapters."""

import pytest
from pydantic import SecretStr


def live(key: SecretStr | None, env_var: str) -> list[pytest.MarkDecorator]:
    """Marks for a case that calls a real, paid service: it runs only under
    ``pytest -m integration``, and is skipped there while its key is unset."""
    return [
        pytest.mark.integration,
        pytest.mark.skipif(key is None, reason=f"{env_var} is not set"),
    ]
