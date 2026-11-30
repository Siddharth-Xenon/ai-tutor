"""Fake ``Embedder`` and ``VectorStore``: in memory, deterministic, offline.

The fake embedder hashes each lowercased word into one of the 1536 dimensions
(a bag of words), so texts that share words score as similar under cosine.
The fake store can lag (eventual consistency) and fail once on demand, and
logs each call's namespace in ``calls``.
"""

import hashlib
import math
import re
from collections.abc import Sequence
from typing import Any

from app.core.ports import VectorMatch

DIMENSIONS = 1536


class FakeEmbedder:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.fail_next: Exception | None = None

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        self.calls.append(list(texts))
        return [_bag_of_words(text) for text in texts]


def _bag_of_words(text: str) -> list[float]:
    vector = [0.0] * DIMENSIONS
    for word in re.findall(r"\w+", text.lower()):
        digest = hashlib.sha256(word.encode()).digest()
        vector[int.from_bytes(digest[:4]) % DIMENSIONS] += 1.0
    if not any(vector):
        vector[0] = 1.0
    return vector


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


type Entry = tuple[list[float], dict[str, Any]]


class FakeVectorStore:
    def __init__(self, *, lag: int = 0) -> None:
        """``lag``: how many reads a fresh upsert stays invisible for."""
        self.namespaces: dict[str, dict[str, Entry]] = {}
        self.index_created = 0
        self.upsert_batches: list[int] = []
        self.fail_next: Exception | None = None
        self.lag = lag
        self.closed = False
        self.calls: list[tuple[str, str]] = []
        """``(method, namespace)`` of every namespaced call, in order."""
        self._pending: list[tuple[int, str, str, Entry]] = []

    def _maybe_fail(self) -> None:
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error

    def _settle(self) -> None:
        still: list[tuple[int, str, str, Entry]] = []
        for reads, namespace, id_, entry in self._pending:
            if reads <= 0:
                self.namespaces.setdefault(namespace, {})[id_] = entry
            else:
                still.append((reads - 1, namespace, id_, entry))
        self._pending = still

    async def ensure_index(self) -> None:
        self.index_created = 1

    async def upsert(
        self,
        namespace: str,
        items: Sequence[tuple[str, list[float], dict[str, Any]]],
    ) -> None:
        self.calls.append(("upsert", namespace))
        self._maybe_fail()
        self.upsert_batches.append(len(items))
        for id_, vector, metadata in items:
            self._pending.append((self.lag, namespace, id_, (vector, dict(metadata))))
        self._settle()

    async def query(
        self, namespace: str, vector: list[float], top_k: int
    ) -> list[VectorMatch]:
        self.calls.append(("query", namespace))
        self._maybe_fail()
        self._settle()
        entries = self.namespaces.get(namespace, {})
        matches = [
            VectorMatch(id_, _cosine(vector, values), dict(metadata))
            for id_, (values, metadata) in entries.items()
        ]
        return sorted(matches, key=lambda m: m.score, reverse=True)[:top_k]

    async def fetch(
        self, namespace: str, ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        self.calls.append(("fetch", namespace))
        self._maybe_fail()
        self._settle()
        entries = self.namespaces.get(namespace, {})
        return {i: dict(entries[i][1]) for i in ids if i in entries}

    async def list_ids(self, namespace: str) -> list[str]:
        self.calls.append(("list_ids", namespace))
        self._maybe_fail()
        self._settle()
        return list(self.namespaces.get(namespace, {}))

    async def delete(self, namespace: str, ids: Sequence[str]) -> None:
        self.calls.append(("delete", namespace))
        self._maybe_fail()
        self._settle()
        entries = self.namespaces.get(namespace, {})
        for id_ in ids:
            entries.pop(id_, None)
        self._pending = [
            p for p in self._pending if not (p[1] == namespace and p[2] in ids)
        ]

    async def close(self) -> None:
        self.closed = True
