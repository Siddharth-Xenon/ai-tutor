"""Seam 1: a Source is ``ready`` only once its vectors are queryable in the
Library namespace; ``init`` and ``reindex`` keep the index in step with SQLite.
Fakes at the ports (ADR-0004)."""

from typing import Any

import httpx
import pytest
from sqlalchemy import update

from app.core.config import LIBRARY_NAMESPACE, Settings
from app.core.container import Container
from app.core.exceptions import VectorStoreError
from app.models.source import Chunk
from tests.api.conftest import fake_container
from tests.fakes.extractor import fake_document
from tests.fakes.vectors import FakeEmbedder, FakeVectorStore

LECTURE = fake_document(
    [
        "# Closures\n\nA closure captures variables.",
        "## Scope\n\nLexical scope decides what a name means.",
        "## Hoisting\n\nDeclarations move to the top.",
    ]
)


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"upsert_batch_size": 2})


async def upload(client: httpx.AsyncClient, data: bytes = LECTURE) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/sources", files={"file": ("l.pdf", data, "application/pdf")}
    )
    assert response.status_code == 202
    (source,) = (await client.get("/api/v1/sources")).json()
    return source


async def test_ready_source_has_its_chunks_in_the_library_without_text(
    client: httpx.AsyncClient, store: FakeVectorStore
) -> None:
    source = await upload(client)

    assert source["status"] == "ready"
    library = store.namespaces[LIBRARY_NAMESPACE]
    assert len(library) == source["chunk_count"] == 3
    for id_, (_vector, metadata) in library.items():
        assert set(metadata) == {"chunk_id", "source_id", "page", "content_hash"}
        assert metadata["chunk_id"] == id_
        assert metadata["source_id"] == source["id"]
    assert sorted(m["page"] for _v, m in library.values()) == [1, 2, 3]


async def test_upserts_are_batched(
    client: httpx.AsyncClient, store: FakeVectorStore
) -> None:
    await upload(client)

    assert store.upsert_batches == [2, 1]


async def test_a_network_failure_marks_the_source_failed_with_a_reason(
    client: httpx.AsyncClient, store: FakeVectorStore
) -> None:
    store.fail_next = VectorStoreError("Pinecone is unreachable: ConnectError.")

    source = await upload(client)

    assert source["status"] == "failed"
    assert source["error"] == "Pinecone is unreachable: ConnectError."


async def test_ready_waits_until_vectors_are_queryable(
    client: httpx.AsyncClient, store: FakeVectorStore
) -> None:
    store.lag = 3

    source = await upload(client)

    assert source["status"] == "ready"
    assert len(store.namespaces[LIBRARY_NAMESPACE]) == 3


async def test_vectors_that_never_become_queryable_fail_the_source(
    client: httpx.AsyncClient, store: FakeVectorStore
) -> None:
    store.lag = 10_000

    source = await upload(client)

    assert source["status"] == "failed"
    assert "not become searchable" in source["error"]


async def test_init_creates_the_index_and_is_safe_to_rerun(
    container: Container, store: FakeVectorStore
) -> None:
    await container.reindex.init()
    await container.reindex.init()

    assert store.index_created == 1


async def test_reindex_skips_unchanged_chunks_and_deletes_orphans(
    client: httpx.AsyncClient,
    container: Container,
    store: FakeVectorStore,
    embedder: FakeEmbedder,
) -> None:
    await upload(client)
    library = store.namespaces[LIBRARY_NAMESPACE]
    changed = next(iter(library))
    library[changed][1]["content_hash"] = "stale"
    library["orphan"] = ([1.0] + [0.0] * 1535, {"chunk_id": "orphan"})
    embedder.calls.clear()

    report = await container.reindex.run()

    assert (report.embedded, report.skipped, report.deleted) == (1, 2, 1)
    assert [len(batch) for batch in embedder.calls] == [1]
    assert "orphan" not in library
    assert library[changed][1]["content_hash"] != "stale"


async def test_reindex_re_embeds_every_chunk_after_an_embedding_model_change(
    client: httpx.AsyncClient,
    settings: Settings,
    store: FakeVectorStore,
    embedder: FakeEmbedder,
) -> None:
    await upload(client)
    embedder.calls.clear()
    switched = fake_container(
        settings.model_copy(update={"embedding_model": "text-embedding-3-large"}),
        embedder=embedder,
        store=store,
    )

    report = await switched.reindex.run()
    again = await switched.reindex.run()
    await switched.database.dispose()

    assert (report.embedded, report.skipped, report.deleted) == (3, 0, 0)
    assert [len(batch) for batch in embedder.calls] == [2, 1]
    assert (again.embedded, again.skipped) == (0, 3)


async def test_reindex_waits_for_new_vectors_not_the_stale_ones_they_replace(
    client: httpx.AsyncClient, settings: Settings, store: FakeVectorStore
) -> None:
    await upload(client)
    library = store.namespaces[LIBRARY_NAMESPACE]
    before = {id_: metadata["content_hash"] for id_, (_v, metadata) in library.items()}
    switched = fake_container(
        settings.model_copy(update={"embedding_model": "text-embedding-3-large"}),
        store=store,
    )
    # The old vectors stay readable under the same ids while the new ones lag.
    store.lag = 3

    await switched.reindex.run()
    await switched.database.dispose()

    after = {id_: metadata["content_hash"] for id_, (_v, metadata) in library.items()}
    assert after.keys() == before.keys()
    assert all(after[id_] != before[id_] for id_ in before)


async def test_reindex_re_chunks_sources_an_older_chunker_cut(
    client: httpx.AsyncClient,
    container: Container,
    store: FakeVectorStore,
    embedder: FakeEmbedder,
) -> None:
    await upload(client)
    # As if an older chunker had cut and indexed these Chunks differently.
    async with container.database.unit_of_work() as session:
        await session.execute(update(Chunk).values(chunker_version="0", text="old"))
    for _vector, metadata in store.namespaces[LIBRARY_NAMESPACE].values():
        metadata["content_hash"] = "embedded from the old chunks"
    embedder.calls.clear()

    report = await container.reindex.run()
    again = await container.reindex.run()

    assert report.rechunked == 1
    assert report.embedded == 3
    embedded = [text for batch in embedder.calls for text in batch]
    assert "A closure captures variables." in embedded[0]
    assert "old" not in embedded
    assert len(store.namespaces[LIBRARY_NAMESPACE]) == 3
    assert (again.rechunked, again.embedded, again.skipped) == (0, 0, 3)
