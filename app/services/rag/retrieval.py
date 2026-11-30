"""Dense retrieval over the Library: embed the query, query Pinecone, load
the winning Chunks from SQLite (the source of truth, ADR-0004)."""

from dataclasses import dataclass

from app.core.database import Database
from app.core.ports import Embedder, VectorStore
from app.repositories.sources import SourceRepository


@dataclass(frozen=True, slots=True)
class Passage:
    """One retrieved Chunk with what a citation needs."""

    chunk_id: int
    filename: str
    page: int
    heading_path: list[str]
    text: str
    score: float


class LibrarySearch:
    """``top_n`` is N, the candidates taken from the vector store before
    keeping the top ``k``. Over-fetching leaves room for hits whose Source is
    no longer ``ready``."""

    def __init__(
        self,
        database: Database,
        embedder: Embedder,
        store: VectorStore,
        *,
        namespace: str,
        top_n: int,
    ) -> None:
        self._database = database
        self._embedder = embedder
        self._store = store
        self._namespace = namespace
        self._top_n = top_n

    async def search(self, query: str, k: int) -> list[Passage]:
        """The top ``k`` Chunks of ``ready`` Sources, best first.

        Vectors whose Chunk is gone or whose Source is not ``ready`` are
        skipped, so a stale index never leaks into results.
        """
        (vector,) = await self._embedder.embed([query])
        matches = await self._store.query(self._namespace, vector, max(self._top_n, k))
        ids = [int(m.id) for m in matches if m.id.isdigit()]
        async with self._database.unit_of_work() as session:
            found = await SourceRepository(session).ready_chunks_by_ids(ids)
        passages: list[Passage] = []
        for match in matches:
            hit = found.get(int(match.id)) if match.id.isdigit() else None
            if hit is None:
                continue
            chunk, filename = hit
            passages.append(
                Passage(
                    chunk_id=chunk.id,
                    filename=filename,
                    page=chunk.page,
                    heading_path=list(chunk.heading_path),
                    text=chunk.text,
                    score=match.score,
                )
            )
            if len(passages) == k:
                break
        return passages
