"""The Library's vector index: embed Chunks, upsert them, wait until searchable.

SQLite is the source of truth; Pinecone holds a derived index keyed by chunk
id with metadata ``chunk_id``, ``source_id``, ``page``, ``content_hash`` and
never the text (ADR-0004). ``reindex`` rebuilds it from SQLite.
"""

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.core.database import Database
from app.core.exceptions import VectorStoreError
from app.core.ports import Embedder, VectorStore
from app.models.source import Chunk
from app.repositories.sources import SourceRepository

LIBRARY = "library"
NOT_SEARCHABLE = "The vectors were stored but did not become searchable in time."


def metadata_of(chunk: Chunk) -> dict[str, Any]:
    return {
        "chunk_id": str(chunk.id),
        "source_id": chunk.source_id,
        "page": chunk.page,
        "content_hash": chunk.content_hash,
    }


class LibraryIndex:
    """Writes Chunks into the ``library`` namespace."""

    def __init__(
        self,
        embedder: Embedder,
        store: VectorStore,
        *,
        batch_size: int,
        visibility_timeout_s: float,
        poll_interval_s: float = 0.05,
    ) -> None:
        self._embedder = embedder
        self._store = store
        self._batch_size = batch_size
        self._timeout = visibility_timeout_s
        self._poll = poll_interval_s

    async def index(self, chunks: Sequence[Chunk]) -> None:
        """Embed and upsert in batches, then wait until every vector is visible.

        Raises ``EmbeddingError`` / ``VectorStoreError`` on network failure and
        ``VectorStoreError`` when the vectors do not become visible in time.
        """
        for start in range(0, len(chunks), self._batch_size):
            batch = chunks[start : start + self._batch_size]
            vectors = await self._embedder.embed([c.text for c in batch])
            await self._store.upsert(
                LIBRARY,
                [
                    (str(c.id), v, metadata_of(c))
                    for c, v in zip(batch, vectors, strict=True)
                ],
            )
        await self._wait_visible([str(c.id) for c in chunks])

    async def _wait_visible(self, ids: list[str]) -> None:
        # Pinecone is eventually consistent: poll until every id reads back.
        deadline = time.monotonic() + self._timeout
        missing = set(ids)
        while True:
            found = await self._store.fetch(LIBRARY, sorted(missing))
            missing -= set(found)
            if not missing:
                return
            if time.monotonic() >= deadline:
                raise VectorStoreError(NOT_SEARCHABLE)
            await asyncio.sleep(self._poll)

    async def remove(self, ids: Sequence[str]) -> None:
        await self._store.delete(LIBRARY, ids)


@dataclass(frozen=True, slots=True)
class ReindexReport:
    embedded: int
    skipped: int
    deleted: int


class ReindexService:
    """``init`` and ``reindex``: the author's commands for the vector index."""

    def __init__(
        self, database: Database, store: VectorStore, library: LibraryIndex
    ) -> None:
        self._database = database
        self._store = store
        self._library = library

    async def init(self) -> None:
        """Create the index (1536 dims, cosine). Safe to rerun."""
        await self._store.ensure_index()

    async def run(self) -> ReindexReport:
        """Re-embed Chunks whose hash changed or that are missing; delete
        vectors whose Chunk no longer exists."""
        async with self._database.unit_of_work() as session:
            chunks = await SourceRepository(session).all_ready_chunks()
        wanted = {str(c.id): c for c in chunks}
        stored_ids = await self._store.list_ids(LIBRARY)
        stored = await self._store.fetch(LIBRARY, stored_ids)

        stale = [
            c
            for id_, c in wanted.items()
            if stored.get(id_, {}).get("content_hash") != c.content_hash
        ]
        orphans = [id_ for id_ in stored_ids if id_ not in wanted]
        if stale:
            await self._library.index(stale)
        if orphans:
            await self._library.remove(orphans)
        return ReindexReport(
            embedded=len(stale), skipped=len(wanted) - len(stale), deleted=len(orphans)
        )
