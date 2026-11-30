"""Demo mode's ``Embedder`` and ``VectorStore``: refuse every call.

Demo chunk ids come from ``demo.db`` and would collide with real ones in the
shared ``library`` namespace, so demo mode never touches the real index.
Playback needs neither: ``search_sources`` answers from the recording.
"""

from collections.abc import Sequence
from typing import Any, NoReturn

from app.core.exceptions import DemoReadOnlyError
from app.core.ports import VectorMatch


def _refuse() -> NoReturn:
    raise DemoReadOnlyError()


class DemoEmbedder:
    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        _refuse()


class DemoVectorStore:
    async def ensure_index(self) -> None:
        _refuse()

    async def upsert(
        self,
        namespace: str,
        items: Sequence[tuple[str, list[float], dict[str, Any]]],
    ) -> None:
        _refuse()

    async def query(
        self, namespace: str, vector: list[float], top_k: int
    ) -> list[VectorMatch]:
        _refuse()

    async def fetch(
        self, namespace: str, ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        _refuse()

    async def list_ids(self, namespace: str) -> list[str]:
        _refuse()

    async def delete(self, namespace: str, ids: Sequence[str]) -> None:
        _refuse()

    async def close(self) -> None:
        """Nothing is open; shutdown must not fail in demo mode."""
