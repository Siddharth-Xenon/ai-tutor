"""The Pinecone adapter offline: Pinecone's replies come from a mock transport.

The live contract is in ``test_vectors.py``; this checks what it cannot reach,
a reply Pinecone should never send and the client's shutdown.
"""

import json
from collections.abc import Awaitable, Callable

import httpx
import pytest

from app.clients.pinecone_store import PineconeVectorStore
from app.core.exceptions import VectorStoreError
from app.core.ports import VectorStore

HOST = "library-abc.svc.pinecone.io"


def _store(
    data_plane: Callable[[httpx.Request], httpx.Response],
) -> PineconeVectorStore:
    """A store whose control plane answers normally and whose data plane is
    ``data_plane``."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.pinecone.io":
            return httpx.Response(200, json={"host": HOST})
        return data_plane(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return PineconeVectorStore("pk-test", "library", cloud="aws", region="x", http=http)


def _reply(body: str) -> Callable[[httpx.Request], httpx.Response]:
    """The data plane answers every request 200 with ``body``."""
    return lambda _request: httpx.Response(200, text=body)


type Call = Callable[[VectorStore], Awaitable[object]]


def _query(store: VectorStore) -> Awaitable[object]:
    return store.query("library", [0.0] * 1536, top_k=3)


def _fetch(store: VectorStore) -> Awaitable[object]:
    return store.fetch("library", ["a"])


def _list_ids(store: VectorStore) -> Awaitable[object]:
    return store.list_ids("library")


@pytest.mark.parametrize("call", [_query, _fetch, _list_ids])
@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(_reply("<html>bad gateway</html>"), id="not-json"),
        pytest.param(
            _reply(
                json.dumps({"matches": [{}], "vectors": {"a": []}, "pagination": 1})
            ),
            id="wrong-shape",
        ),
        pytest.param(
            _reply(json.dumps({"vectors": [{}], "matches": [{"id": "a"}]})),
            id="missing-keys",
        ),
    ],
)
async def test_a_malformed_reply_raises_vector_store_error(
    call: Call,
    reply: Callable[[httpx.Request], httpx.Response],
) -> None:
    store = _store(reply)

    with pytest.raises(VectorStoreError, match="Pinecone"):
        await call(store)


async def test_a_malformed_host_lookup_raises_vector_store_error() -> None:
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={}))
    )
    store = PineconeVectorStore(
        "pk-test", "library", cloud="aws", region="x", http=http
    )

    with pytest.raises(VectorStoreError, match="Pinecone"):
        await store.list_ids("library")


async def test_close_releases_the_http_client() -> None:
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    )
    store = PineconeVectorStore(
        "pk-test", "library", cloud="aws", region="x", http=http
    )

    await store.close()

    assert http.is_closed
