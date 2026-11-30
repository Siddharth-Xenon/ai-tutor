"""The Library's vector index: embed Chunks, upsert them, wait until searchable.

SQLite is the source of truth; Pinecone holds a derived index keyed by chunk
id with metadata ``chunk_id``, ``source_id``, ``page``, ``content_hash`` and
never the text (ADR-0004). ``reindex`` rebuilds it from SQLite.

A vector's ``content_hash`` covers everything that shapes it: the Chunk's
text, the chunker version that cut it and the embedding model. Changing any of
them makes the stored vector stale, so ``reindex`` embeds it again.
"""

import asyncio
import hashlib
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.database import Database
from app.core.exceptions import VectorStoreError
from app.core.ports import Embedder, VectorStore
from app.models.source import Chunk
from app.repositories.sources import SourceRepository

NOT_SEARCHABLE = "The vectors were stored but did not become searchable in time."


def vector_hash(chunk: Chunk, embedding_model: str) -> str:
    """The ``content_hash`` a fresh vector of ``chunk`` carries."""
    parts = (embedding_model, chunk.chunker_version, chunk.content_hash)
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def metadata_of(chunk: Chunk, embedding_model: str) -> dict[str, Any]:
    return {
        "chunk_id": str(chunk.id),
        "source_id": chunk.source_id,
        "page": chunk.page,
        "content_hash": vector_hash(chunk, embedding_model),
    }


class LibraryIndex:
    """Writes Chunks into ``namespace``: the Library's (``library``), or one
    of its own for a run that must not touch it (the demo recorder)."""

    def __init__(
        self,
        embedder: Embedder,
        store: VectorStore,
        *,
        namespace: str,
        embedding_model: str,
        batch_size: int,
        visibility_timeout_s: float,
        poll_interval_s: float = 0.05,
    ) -> None:
        self.namespace = namespace
        self._embedder = embedder
        self._store = store
        self._embedding_model = embedding_model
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
                self.namespace,
                [
                    (str(c.id), v, metadata_of(c, self._embedding_model))
                    for c, v in zip(batch, vectors, strict=True)
                ],
            )
        await self._wait_visible(chunks)

    def is_current(self, chunk: Chunk, metadata: dict[str, Any] | None) -> bool:
        """Whether a stored vector's ``metadata`` matches ``chunk`` as it
        would be embedded now."""
        expected = vector_hash(chunk, self._embedding_model)
        return metadata is not None and metadata.get("content_hash") == expected

    async def _wait_visible(self, chunks: Sequence[Chunk]) -> None:
        # Pinecone is eventually consistent: poll until every id reads back
        # with the new hash. An id alone is not enough: a re-embedded Chunk's
        # old vector has the same id and is readable at once.
        deadline = time.monotonic() + self._timeout
        missing = {str(c.id): c for c in chunks}
        while True:
            found = await self._store.fetch(self.namespace, sorted(missing))
            for id_, metadata in found.items():
                if self.is_current(missing[id_], metadata):
                    del missing[id_]
            if not missing:
                return
            if time.monotonic() >= deadline:
                raise VectorStoreError(NOT_SEARCHABLE)
            await asyncio.sleep(self._poll)

    async def remove(self, ids: Sequence[str]) -> None:
        await self._store.delete(self.namespace, ids)


@dataclass(frozen=True, slots=True)
class ReindexReport:
    rechunked: int
    """Sources cut again because an older chunker cut them."""
    embedded: int
    skipped: int
    deleted: int


class ReindexService:
    """``init`` and ``reindex``: the author's commands for the vector index.

    ``rechunk`` re-chunks the Sources an older chunker cut and returns how
    many (``IngestionService.rechunk_outdated``); it is passed in because
    ingestion depends on this module.
    """

    def __init__(
        self,
        database: Database,
        store: VectorStore,
        library: LibraryIndex,
        rechunk: Callable[[], Awaitable[int]],
    ) -> None:
        self._database = database
        self._store = store
        self._library = library
        self._rechunk = rechunk

    async def init(self) -> None:
        """Create the index (1536 dims, cosine). Safe to rerun."""
        await self._store.ensure_index()

    async def run(self) -> ReindexReport:
        """Re-chunk Sources an older chunker cut, re-embed Chunks whose hash
        changed or that are missing, then delete vectors whose Chunk no
        longer exists."""
        rechunked = await self._rechunk()
        async with self._database.unit_of_work() as session:
            chunks = await SourceRepository(session).all_ready_chunks()
        wanted = {str(c.id): c for c in chunks}
        stored_ids = await self._store.list_ids(self._library.namespace)
        stored = await self._store.fetch(self._library.namespace, stored_ids)

        stale = [
            c
            for id_, c in wanted.items()
            if not self._library.is_current(c, stored.get(id_))
        ]
        orphans = [id_ for id_ in stored_ids if id_ not in wanted]
        if stale:
            await self._library.index(stale)
        if orphans:
            await self._library.remove(orphans)
        return ReindexReport(
            rechunked=rechunked,
            embedded=len(stale),
            skipped=len(wanted) - len(stale),
            deleted=len(orphans),
        )
