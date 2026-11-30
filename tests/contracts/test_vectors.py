"""Seam 2: every ``Embedder`` and ``VectorStore`` honours the same contract.

Runs against the fakes; the OpenAI and Pinecone cases are integration tests
(``pytest -m integration``; each uses its own namespace and cleans up after
itself).
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest

from app.core.config import Settings
from app.core.container import build_embedder, build_vector_store
from app.core.ports import Embedder, VectorStore
from tests.contracts.conftest import live
from tests.fakes.vectors import FakeEmbedder, FakeVectorStore

EMBEDDERS = [
    pytest.param(FakeEmbedder, id="fake"),
    pytest.param(
        lambda: build_embedder(Settings()),
        id="openai",
        marks=live(Settings().openai_api_key, "OPENAI_API_KEY"),
    ),
]

STORES = [
    pytest.param(FakeVectorStore, id="fake"),
    pytest.param(
        lambda: build_vector_store(Settings()),
        id="pinecone",
        marks=live(Settings().pinecone_api_key, "PINECONE_API_KEY"),
    ),
]


@pytest.mark.parametrize("make_embedder", EMBEDDERS)
async def test_embedder_returns_one_1536_vector_per_text_and_related_is_closer(
    make_embedder: Callable[[], Embedder],
) -> None:
    embedder = make_embedder()
    store = FakeVectorStore()  # only for its cosine ranking

    texts = [
        "A closure captures variables from its enclosing scope.",
        "Bake the bread at 200 degrees for forty minutes.",
    ]
    vectors = await embedder.embed(texts)
    (query,) = await embedder.embed(["closure captures enclosing scope variables"])

    assert [len(v) for v in vectors] == [1536, 1536]
    await store.upsert("ns", [("code", vectors[0], {}), ("bread", vectors[1], {})])
    best = await store.query("ns", query, top_k=2)
    assert [m.id for m in best] == ["code", "bread"]
    assert await embedder.embed([]) == []


async def _eventually[T](
    read: Callable[[], Awaitable[T]], done: Callable[[T], bool]
) -> T:
    """Pinecone is eventually consistent: poll until a read settles."""
    value = await read()
    for _ in range(60):
        if done(value):
            break
        await asyncio.sleep(1)
        value = await read()
    return value


def _unit(i: int) -> list[float]:
    vector = [0.0] * 1536
    vector[i] = 1.0
    return vector


@pytest.fixture(params=STORES)
async def store(request: pytest.FixtureRequest) -> VectorStore:
    built: VectorStore = request.param()
    await built.ensure_index()
    return built


@pytest.fixture
async def namespace(store: VectorStore) -> AsyncIterator[str]:
    name = f"contract-{uuid.uuid4().hex[:8]}"
    yield name
    await store.delete(name, await store.list_ids(name))


async def test_upsert_then_query_ranks_by_similarity_with_metadata(
    store: VectorStore, namespace: str
) -> None:
    await store.upsert(
        namespace,
        [("a", _unit(0), {"page": 1}), ("b", _unit(1), {"page": 2})],
    )

    matches = await _eventually(
        lambda: store.query(namespace, _unit(1), top_k=2), lambda m: len(m) == 2
    )

    assert [m.id for m in matches] == ["b", "a"]
    assert matches[0].metadata == {"page": 2}
    assert matches[0].score > matches[1].score
    fetched = await store.fetch(namespace, ["a", "missing"])
    assert fetched == {"a": {"page": 1}}


async def test_namespaces_are_isolated(store: VectorStore, namespace: str) -> None:
    other = f"{namespace}-other"
    await store.upsert(namespace, [("a", _unit(0), {})])
    await store.upsert(other, [("z", _unit(0), {})])
    try:
        ids = await _eventually(lambda: store.list_ids(namespace), lambda i: bool(i))
        matches = await store.query(namespace, _unit(0), top_k=5)
        assert ids == ["a"]
        assert [m.id for m in matches] == ["a"]
    finally:
        await store.delete(other, ["z"])


async def test_delete_removes_vectors(store: VectorStore, namespace: str) -> None:
    await store.upsert(namespace, [("a", _unit(0), {}), ("b", _unit(1), {})])
    await _eventually(lambda: store.list_ids(namespace), lambda i: len(i) == 2)

    await store.delete(namespace, ["a"])

    ids = await _eventually(lambda: store.list_ids(namespace), lambda i: len(i) == 1)
    assert ids == ["b"]


async def test_an_empty_namespace_reads_as_empty(
    store: VectorStore, namespace: str
) -> None:
    assert await store.query(namespace, _unit(0), top_k=3) == []
    assert await store.list_ids(namespace) == []
    assert await store.fetch(namespace, ["a"]) == {}
    await store.delete(namespace, ["a"])  # deleting nothing is fine
