---
status: accepted
---

# Pinecone as the vector store

Supersedes [ADR-0003](0003-qdrant-server-from-day-one.md).

The vector index is Pinecone, a managed cloud service, behind the `VectorStore` interface. We chose it over a self-run Qdrant server so there is no server process to install or run locally, which fits the rule that the app runs without Docker. Pinecone serves dense retrieval only and holds no sparse vectors; any keyword search runs outside it. We supply our own OpenAI `text-embedding-3-small` vectors (1536 dimensions, cosine) rather than Pinecone's hosted embedding models, so the vectors are not tied to Pinecone. SQLite stays the source of truth for chunk text. Pinecone holds a derived index keyed by chunk ID, with minimal metadata (`chunk_id`, `source_id`, `page`, and a content hash for spotting duplicate or changed chunks), and a `reindex` command can rebuild it. The Library lives in a `library` namespace, and each eval run uses its own `eval-<timestamp>` namespace, which is deleted afterwards. The demo recorder (`scripts/record_demo.py`) likewise records into `demo-recording` and empties it before and after, because a fresh fixture's chunk IDs would overwrite the Library's.

## Considered Options

- **sqlite-vec (or another embedded store).** At v1's scale, a few thousand chunks, it would be fast enough, it also needs no server, and the vectors would stay on the machine. We chose Pinecone anyway because the project aims to be close to production. With the derived index in a separate network service, ingestion has to handle what such a service brings: batched upserts, network failures, eventual consistency and a rebuild path. The `VectorStore` contract tests also run against a real remote store. An embedded store in the same SQLite file would blur the line between the source of truth and the derived index. If the network dependency stops being worth it, sqlite-vec is the replacement.
- **A self-run Qdrant server** (ADR-0003). It needs a server process to install and keep running.
- **Chroma and pgvector.** See ADR-0003.

## Consequences

- Chunk embeddings and their metadata leave the machine and live in Pinecone's cloud. The app needs a `PINECONE_API_KEY` and network access, and Pinecone is one more provider account to hold a key for, alongside Anthropic and OpenAI.
- Pinecone is eventually consistent: a vector may not be queryable for a short time after it is upserted. A Source is marked `ready` only once its vectors are queryable, and an eval run waits until its namespace holds the expected number of vectors before scoring.
- The optional reranker (a config switch compared in Experiment 2) is Pinecone's hosted one, behind its own `Reranker` port. Leaving Pinecone means replacing that adapter as well. Not built yet: the port is declared in `core/ports.py`, with no adapter or switch, so retrieval is dense only.
- There is no persistent local Pinecone (Pinecone Local is an in-memory Docker emulator), so unit tests use an in-memory fake `VectorStore` that exists only in the test suite.
- Moving to another store later means writing another `VectorStore` implementation and running `reindex`.
