---
status: superseded by ADR-0004
---

# Qdrant server from day one, with no embedded vector store

> Superseded by [ADR-0004](0004-pinecone-as-vector-store.md). Kept as the record of the vector stores compared.

The vector index is a Qdrant server, behind a `VectorStore` interface. The app must run without Docker, so in development Qdrant runs as its native Windows binary; Docker Compose gets added only when explicitly requested. There is no embedded or in-process mode. Retrieval is dense-only (OpenAI `text-embedding-3-small`). SQLite stays the source of truth for chunk text, so Qdrant holds a derived index keyed by chunk ID that a `reindex` command can rebuild.

We chose this over Chroma (no PyPI release since May 2026, and hybrid search is Chroma Cloud only), pgvector (it pulls toward moving all data to Postgres), and embedded LanceDB or sqlite-vec (neither has an open-source server path). Running one server everywhere means dev and "live" share one code path. Qdrant also keeps sparse/BM25 hybrid search available without a migration if we later reverse the dense-only decision.

## Consequences

Running the app needs a Qdrant server process (native binary, reached at `QDRANT_URL`); Docker is not required. Each eval run creates its own `eval_<timestamp>` collection and deletes it afterwards, so it never touches the Library's collection. Unit tests use an in-memory fake `VectorStore` that exists only in the test suite.
