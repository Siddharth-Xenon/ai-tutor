"""``VectorStore`` over Pinecone's REST API (serverless, cosine, 1536 dims).

Plain ``httpx`` rather than the SDK: five endpoints, fully async, and every
failure maps to ``VectorStoreError``. The data-plane host is looked up once
from the control plane and cached.
"""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from typing import Any

import httpx

from app.core.exceptions import VectorStoreError
from app.core.ports import VectorMatch

CONTROL_PLANE = "https://api.pinecone.io"
API_VERSION = "2025-04"
DIMENSIONS = 1536
FETCH_BATCH = 100  # ids per fetch request, to keep the URL short


@contextmanager
def _reading(what: str) -> Generator[None]:
    """Maps a reply that is not JSON, or not the expected shape, to
    ``VectorStoreError`` (a proxy's HTML error page, an API version change)."""
    try:
        yield
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise VectorStoreError(
            f"Pinecone sent an unreadable {what} reply: {type(exc).__name__}."
        ) from exc


class PineconeVectorStore:
    def __init__(
        self,
        api_key: str | None,
        index: str,
        *,
        cloud: str,
        region: str,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        """``api_key`` is ``None`` when none is configured; every call fails."""
        self._api_key = api_key
        self._index = index
        self._cloud = cloud
        self._region = region
        self._http = http or httpx.AsyncClient(timeout=30.0)
        self._host: str | None = None

    def _headers(self) -> dict[str, str]:
        if self._api_key is None:
            raise VectorStoreError("PINECONE_API_KEY is not set.")
        return {"Api-Key": self._api_key, "X-Pinecone-Api-Version": API_VERSION}

    async def _send(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        params: Sequence[tuple[str, str]] = (),
        ok: tuple[int, ...] = (),
    ) -> httpx.Response:
        try:
            response = await self._http.request(
                method,
                url,
                json=json,
                params=[(k, v) for k, v in params],
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            raise VectorStoreError(
                f"Pinecone is unreachable: {type(exc).__name__}."
            ) from exc
        if response.is_error and response.status_code not in ok:
            raise VectorStoreError(
                f"Pinecone refused {method} {url.rsplit('/', 1)[-1]}: "
                f"HTTP {response.status_code}."
            )
        return response

    async def ensure_index(self) -> None:
        """Create the index (1536 dims, cosine, serverless) unless it exists."""
        await self._send(
            "POST",
            f"{CONTROL_PLANE}/indexes",
            json={
                "name": self._index,
                "dimension": DIMENSIONS,
                "metric": "cosine",
                "spec": {"serverless": {"cloud": self._cloud, "region": self._region}},
            },
            ok=(409,),  # already exists
        )

    async def _data_url(self, path: str) -> str:
        if self._host is None:
            response = await self._send("GET", f"{CONTROL_PLANE}/indexes/{self._index}")
            with _reading("index"):
                self._host = str(response.json()["host"])
        return f"https://{self._host}{path}"

    async def upsert(
        self,
        namespace: str,
        items: Sequence[tuple[str, list[float], dict[str, Any]]],
    ) -> None:
        if not items:
            return
        vectors = [{"id": i, "values": v, "metadata": m} for i, v, m in items]
        await self._send(
            "POST",
            await self._data_url("/vectors/upsert"),
            json={"vectors": vectors, "namespace": namespace},
        )

    async def query(
        self, namespace: str, vector: list[float], top_k: int
    ) -> list[VectorMatch]:
        response = await self._send(
            "POST",
            await self._data_url("/query"),
            json={
                "namespace": namespace,
                "vector": vector,
                "topK": top_k,
                "includeMetadata": True,
            },
        )
        with _reading("query"):
            return [
                VectorMatch(
                    str(m["id"]), float(m["score"]), dict(m.get("metadata") or {})
                )
                for m in response.json().get("matches", [])
            ]

    async def fetch(
        self, namespace: str, ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for start in range(0, len(ids), FETCH_BATCH):
            params = [("namespace", namespace)]
            params += [("ids", i) for i in ids[start : start + FETCH_BATCH]]
            response = await self._send(
                "GET", await self._data_url("/vectors/fetch"), params=params
            )
            with _reading("fetch"):
                vectors: dict[str, Any] = response.json().get("vectors", {})
                for id_, vector in vectors.items():
                    found[id_] = dict(vector.get("metadata") or {})
        return found

    async def list_ids(self, namespace: str) -> list[str]:
        ids: list[str] = []
        token: str | None = None
        while True:
            params = [("namespace", namespace), ("limit", "100")]
            if token:
                params.append(("paginationToken", token))
            response = await self._send(
                "GET", await self._data_url("/vectors/list"), params=params
            )
            with _reading("list"):
                body: dict[str, Any] = response.json()
                ids += [str(v["id"]) for v in body.get("vectors", [])]
                pagination: dict[str, Any] = body.get("pagination") or {}
                token = str(pagination["next"]) if pagination.get("next") else None
            if not token:
                return ids

    async def delete(self, namespace: str, ids: Sequence[str]) -> None:
        if not ids:
            return
        for start in range(0, len(ids), 1000):  # Pinecone's per-request limit
            await self._send(
                "POST",
                await self._data_url("/vectors/delete"),
                json={"ids": list(ids[start : start + 1000]), "namespace": namespace},
                ok=(404,),  # an unknown namespace holds nothing to delete
            )

    async def close(self) -> None:
        await self._http.aclose()
