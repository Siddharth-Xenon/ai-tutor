"""Seam 1: a Source is ``ready`` only once its vectors are queryable in the
Library namespace; ``init`` and ``reindex`` keep the index in step with SQLite.
Fakes at the ports (ADR-0004)."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.container import Container, build_container
from app.core.exceptions import VectorStoreError
from app.main import create_app, prepare
from app.services.rag.indexing import LIBRARY
from tests.fakes.extractor import FakeExtractor, fake_document
from tests.fakes.model import ScriptedModelClient
from tests.fakes.vectors import FakeEmbedder, FakeVectorStore

LECTURE = fake_document(
    [
        "# Closures\n\nA closure captures variables.",
        "## Scope\n\nLexical scope decides what a name means.",
        "## Hoisting\n\nDeclarations move to the top.",
    ]
)


@pytest.fixture
def store() -> FakeVectorStore:
    return FakeVectorStore()


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
async def container(
    tmp_path: Path, store: FakeVectorStore, embedder: FakeEmbedder
) -> AsyncIterator[Container]:
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        upload_dir=str(tmp_path / "uploads"),
        upsert_batch_size=2,
        visibility_timeout_s=0.5,
    )
    built = build_container(
        settings,
        model_client=ScriptedModelClient(),
        extractor=FakeExtractor(),
        embedder=embedder,
        vector_store=store,
    )
    await prepare(built)
    yield built
    await built.database.dispose()


@pytest.fixture
async def client(container: Container) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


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
    library = store.namespaces[LIBRARY]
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
    assert len(store.namespaces[LIBRARY]) == 3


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
    library = store.namespaces[LIBRARY]
    changed = next(iter(library))
    library[changed][1]["content_hash"] = "stale"
    library["orphan"] = ([1.0] + [0.0] * 1535, {"chunk_id": "orphan"})
    embedder.calls.clear()

    report = await container.reindex.run()

    assert (report.embedded, report.skipped, report.deleted) == (1, 2, 1)
    assert [len(batch) for batch in embedder.calls] == [1]
    assert "orphan" not in library
    assert library[changed][1]["content_hash"] != "stale"
