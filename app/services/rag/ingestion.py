"""Background ingestion: register an upload, then extract, chunk and store it.

Lifecycle of a Source: ``processing`` -> ``ready`` | ``failed``.

- ``upload`` stores the file and registers the Source; it is cheap and runs in
  the request. Uploads are deduplicated by sha256: a known ``ready`` or
  ``processing`` Source is returned as is, a ``failed`` one is reset to
  ``processing`` and ingested again on the same row.
- ``ingest`` runs as a background task and never raises: every failure ends
  as ``failed`` with a reason the User can read.
- ``fail_interrupted`` runs on startup: nothing is ingesting yet, so any
  Source still ``processing`` was cut off by a restart.

A Source becomes ``ready`` only once its chunks are stored, embedded and
queryable in the Library's vector index (ADR-0004). Vectors left by an
earlier attempt's chunks are deleted first.
"""

import asyncio
import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.core.database import Database
from app.core.exceptions import AppError, NotAPdfError, SourceNotFoundError
from app.core.ports import Extractor
from app.models.source import Chunk, Source, SourceStatus
from app.repositories.sources import SourceRepository
from app.services.rag.chunker import CHUNKER_VERSION, ChunkDraft, chunk_pages
from app.services.rag.indexing import LibraryIndex

logger = logging.getLogger(__name__)

INTERRUPTED = "interrupted"
NO_TEXT = "The PDF has no text layer (scanned pages are not read in v1)."
UNEXPECTED = "Ingestion failed unexpectedly."


@dataclass(frozen=True, slots=True)
class SourceInfo:
    id: str
    filename: str
    status: SourceStatus
    error: str | None
    page_count: int | None
    skipped_pages: list[int]
    chunk_count: int
    created_at: datetime

    @classmethod
    def of(cls, row: Source, chunk_count: int) -> SourceInfo:
        return cls(
            id=row.id,
            filename=row.filename,
            status=row.status,
            error=row.error,
            page_count=row.page_count,
            skipped_pages=list(row.skipped_pages),
            chunk_count=chunk_count,
            created_at=row.created_at,
        )


@dataclass(frozen=True, slots=True)
class Upload:
    """The Source an upload resolved to, and whether ingestion must run."""

    source: SourceInfo
    needs_ingestion: bool


def _rows(source_id: str, drafts: list[ChunkDraft]) -> list[Chunk]:
    return [
        Chunk(
            source_id=source_id,
            ordinal=i,
            page=d.page,
            heading_path=d.heading_path,
            text=d.text,
            token_count=d.token_count,
            content_hash=d.content_hash,
            chunker_version=d.chunker_version,
        )
        for i, d in enumerate(drafts)
    ]


class IngestionService:
    def __init__(
        self,
        database: Database,
        extractor: Extractor,
        library: LibraryIndex,
        upload_dir: str,
    ) -> None:
        self._database = database
        self._library = library
        self._extractor = extractor
        self._upload_dir = Path(upload_dir)

    def _path(self, sha256: str) -> Path:
        return self._upload_dir / f"{sha256}.pdf"

    async def upload(self, filename: str, data: bytes) -> Upload:
        """Store the file and register (or reuse) its Source."""
        if not filename.lower().endswith(".pdf"):
            raise NotAPdfError(filename)
        # Hashing and writing up to 50 MB would stall every other request.
        sha256 = await asyncio.to_thread(self._store, data)

        async with self._database.unit_of_work() as session:
            repository = SourceRepository(session)
            existing = await repository.by_sha256(sha256)
            if existing is None:
                row = await repository.add(str(uuid.uuid7()), filename, sha256)
                return Upload(SourceInfo.of(row, 0), needs_ingestion=True)
            if existing.status != "failed":
                count = await repository.count_chunks(existing.id)
                return Upload(SourceInfo.of(existing, count), needs_ingestion=False)
            # Retry a failed Source in place, so its id stays stable.
            existing.status, existing.error = "processing", None
            count = await repository.count_chunks(existing.id)
            return Upload(SourceInfo.of(existing, count), needs_ingestion=True)

    def _store(self, data: bytes) -> str:
        """Write the file under its sha256 unless it is there; return the hash.
        Blocking: run it in a thread."""
        sha256 = hashlib.sha256(data).hexdigest()
        self._upload_dir.mkdir(parents=True, exist_ok=True)
        path = self._path(sha256)
        if not path.exists():
            path.write_bytes(data)
        return sha256

    async def ingest(self, source_id: str) -> None:
        """Extract, chunk and store one Source. Never raises."""
        try:
            await self._ingest(source_id)
        except AppError as exc:
            await self._fail(source_id, exc.message)
        except Exception:
            logger.exception("Ingestion of Source %s failed", source_id)
            await self._fail(source_id, UNEXPECTED)

    async def _ingest(self, source_id: str) -> None:
        async with self._database.unit_of_work() as session:
            row = await SourceRepository(session).get(source_id)
            if row is None:
                raise SourceNotFoundError(source_id)
            sha256 = row.sha256

        pages = await self._extractor.extract(str(self._path(sha256)))
        skipped = [p.number for p in pages if not p.text.strip()]
        # Token counting over a whole book is CPU-bound: off the event loop.
        drafts = await asyncio.to_thread(chunk_pages, pages)
        if not drafts:
            await self._fail(source_id, NO_TEXT, page_count=len(pages))
            return

        async with self._database.unit_of_work() as session:
            repository = SourceRepository(session)
            row = await repository.get(source_id)
            if row is None:
                raise SourceNotFoundError(source_id)
            previous = [str(i) for i in await repository.chunk_ids(source_id)]
            chunks = _rows(source_id, drafts)
            await repository.replace_chunks(source_id, chunks)
            row.page_count, row.skipped_pages = len(pages), skipped

        # Network work runs outside any transaction; the Source stays
        # ``processing`` until its vectors are queryable.
        if previous:
            await self._library.remove(previous)
        await self._library.index(chunks)

        async with self._database.unit_of_work() as session:
            row = await SourceRepository(session).get(source_id)
            if row is None:
                raise SourceNotFoundError(source_id)
            row.status, row.error = "ready", None

    async def rechunk_outdated(self) -> int:
        """Re-chunk, from its stored PDF, every ``ready`` Source whose Chunks
        an older chunker cut. Returns how many Sources were re-chunked.

        Only SQLite changes: the Source stays ``ready`` and ``reindex`` then
        embeds the new Chunks and deletes the vectors of the old ones.
        Extraction failures (a missing PDF) raise, so ``reindex`` stops loudly.
        """
        async with self._database.unit_of_work() as session:
            outdated = await SourceRepository(
                session
            ).ready_sources_chunked_by_other_than(CHUNKER_VERSION)
            targets = [(row.id, row.sha256) for row in outdated]
        for source_id, sha256 in targets:
            pages = await self._extractor.extract(str(self._path(sha256)))
            drafts = await asyncio.to_thread(chunk_pages, pages)
            async with self._database.unit_of_work() as session:
                await SourceRepository(session).replace_chunks(
                    source_id, _rows(source_id, drafts)
                )
        return len(targets)

    async def _fail(
        self, source_id: str, reason: str, *, page_count: int | None = None
    ) -> None:
        async with self._database.unit_of_work() as session:
            row = await SourceRepository(session).get(source_id)
            if row is None:
                return
            row.status, row.error = "failed", reason
            if page_count is not None:
                row.page_count = page_count

    async def list_all(self) -> list[SourceInfo]:
        async with self._database.unit_of_work() as session:
            rows = await SourceRepository(session).list_with_chunk_counts()
            return [SourceInfo.of(row, count) for row, count in rows]

    async def fail_interrupted(self) -> None:
        """Startup rule: any Source still ``processing`` was cut off."""
        async with self._database.unit_of_work() as session:
            await SourceRepository(session).fail_all_processing(INTERRUPTED)
