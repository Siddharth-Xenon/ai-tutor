"""SQL for Sources and their Chunks."""

from collections.abc import Sequence

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.source import Chunk, Source


class SourceRepository:
    """Reads and writes inside the caller's Unit of Work; never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, source_id: str, filename: str, sha256: str) -> Source:
        source = Source(
            id=source_id, filename=filename, sha256=sha256, status="processing"
        )
        self._session.add(source)
        await self._session.flush()
        return source

    async def get(self, source_id: str) -> Source | None:
        return await self._session.get(Source, source_id)

    async def by_sha256(self, sha256: str) -> Source | None:
        result = await self._session.execute(
            select(Source).where(Source.sha256 == sha256)
        )
        return result.scalar_one_or_none()

    async def list_with_chunk_counts(self) -> Sequence[tuple[Source, int]]:
        """Every Source, newest first, with how many Chunks it has."""
        counts = (
            select(Chunk.source_id, func.count(Chunk.id).label("n"))
            .group_by(Chunk.source_id)
            .subquery()
        )
        result = await self._session.execute(
            select(Source, func.coalesce(counts.c.n, 0))
            .outerjoin(counts, counts.c.source_id == Source.id)
            .order_by(Source.created_at.desc(), Source.id.desc())
        )
        return [(row[0], int(row[1])) for row in result.all()]

    async def count_chunks(self, source_id: str) -> int:
        result = await self._session.execute(
            select(func.count(Chunk.id)).where(Chunk.source_id == source_id)
        )
        return int(result.scalar_one())

    async def replace_chunks(self, source_id: str, chunks: Sequence[Chunk]) -> None:
        """Drop any Chunks from an earlier attempt, then store ``chunks``."""
        await self._session.execute(delete(Chunk).where(Chunk.source_id == source_id))
        self._session.add_all(chunks)
        await self._session.flush()

    async def chunk_ids(self, source_id: str) -> list[int]:
        result = await self._session.execute(
            select(Chunk.id).where(Chunk.source_id == source_id)
        )
        return list(result.scalars().all())

    async def all_ready_chunks(self) -> Sequence[Chunk]:
        """Every Chunk of every ``ready`` Source: what the Library should hold."""
        result = await self._session.execute(
            select(Chunk)
            .join(Source, Source.id == Chunk.source_id)
            .where(Source.status == "ready")
            .order_by(Chunk.id)
        )
        return result.scalars().all()

    async def ready_sources_chunked_by_other_than(
        self, chunker_version: str
    ) -> Sequence[Source]:
        """``ready`` Sources with any Chunk not cut by ``chunker_version``."""
        outdated = select(Chunk.source_id).where(
            Chunk.chunker_version != chunker_version
        )
        result = await self._session.execute(
            select(Source)
            .where(Source.status == "ready", Source.id.in_(outdated))
            .order_by(Source.created_at, Source.id)
        )
        return result.scalars().all()

    async def ready_chunks_by_ids(
        self, chunk_ids: Sequence[int]
    ) -> dict[int, tuple[Chunk, str]]:
        """Those ``chunk_ids`` whose Source is ``ready``, with its filename."""
        if not chunk_ids:
            return {}
        result = await self._session.execute(
            select(Chunk, Source.filename)
            .join(Source, Source.id == Chunk.source_id)
            .where(Source.status == "ready", Chunk.id.in_(chunk_ids))
        )
        return {row[0].id: (row[0], row[1]) for row in result.all()}

    async def ready_filenames(self) -> list[str]:
        """Filenames of every ``ready`` Source, oldest first."""
        result = await self._session.execute(
            select(Source.filename)
            .where(Source.status == "ready")
            .order_by(Source.created_at, Source.id)
        )
        return list(result.scalars().all())

    async def fail_all_processing(self, reason: str) -> None:
        """Mark every ``processing`` Source ``failed``."""
        await self._session.execute(
            update(Source)
            .where(Source.status == "processing")
            .values(status="failed", error=reason)
        )
