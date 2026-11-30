# Project structure

`app/` follows the standard FastAPI template layers: `api/`, `core/`, `models/`, `schemas/`, `services/`, plus `repositories/`, `clients/`, `prompts/` and `utils/`. The business logic inside `services/` is split into four packages (agent runtime, tutor, learning, RAG) so the boundaries the design depends on stay visible. Vocabulary follows [GLOSSARY.md](../GLOSSARY.md).

```
ai_tutor/
├── app/
│   ├── main.py                    # create_app(): middleware, exception handlers, root router
│   ├── cli.py                     # `init`, `reindex`, `demo`
│   │
│   ├── api/                       # HTTP semantics only: no business logic, no SQL
│   │   ├── deps.py                # Depends() providers: session, services from the container
│   │   ├── sse.py                 # SSE encoding, disconnect detection
│   │   └── v1/
│   │       ├── router.py          # Includes every endpoint router under /api/v1
│   │       └── endpoints/         # conversations.py, quizzes.py, sources.py
│   │
│   ├── core/                      # Application-wide configuration and wiring
│   │   ├── config.py              # Pydantic-Settings: keys, models, efforts, caps, retrieval switches, prices
│   │   ├── database.py            # Async engine (aiosqlite), session factory, FTS5 setup, Unit of Work
│   │   ├── exceptions.py          # AppError hierarchy (e.g. QuizPending → 409) and the global handlers
│   │   ├── ports.py               # The six ports: ModelClient, Embedder, VectorStore, Reranker, Extractor, Tracer
│   │   └── container.py           # The one factory: wires clients, repositories and services
│   │
│   ├── models/                    # SQLAlchemy ORM entities, one file per table group
│   │   ├── conversation.py        # Conversation, Message (content blocks as JSON, usage beside them)
│   │   ├── agent_run.py           # AgentRun (Tutor, Researcher, Grader, Visualizer runs)
│   │   ├── quiz.py                # Quiz, QuizAnswer
│   │   ├── concept.py             # Concept, Mastery, LearningEvent
│   │   └── source.py              # Source, Chunk (+ the FTS5 table, created in core/database.py)
│   │
│   ├── schemas/                   # Pydantic v2 ingress and egress shapes
│   │   ├── conversation.py
│   │   ├── quiz.py
│   │   ├── source.py
│   │   └── events.py              # SSE event shapes
│   │
│   ├── repositories/              # The only code that runs SQL, one per table group
│   │   ├── conversations.py
│   │   ├── agent_runs.py
│   │   ├── quizzes.py
│   │   ├── concepts.py
│   │   └── sources.py             # Sources and Chunks, including FTS5 queries
│   │
│   ├── services/                  # Business logic. Never imports fastapi.
│   │   ├── agent/                 # Generic agent runtime. Imports nothing from the other services.
│   │   │   ├── loop.py            # AgentLoop: stop reasons, concurrent tools, caps, pause signal
│   │   │   ├── spec.py            # AgentSpec: prompt, tools, model, effort, iteration cap
│   │   │   ├── tool.py            # Tool interface + registry (Command + Registry), input validation
│   │   │   ├── subagent.py        # Runs an AgentSpec as a child run; agent-as-tool wrapper
│   │   │   ├── recovery.py        # Tail repair
│   │   │   ├── events.py          # Run events tagged with run_id (Observer)
│   │   │   ├── tracing.py         # No-op tracer, current_span, run summaries for spans (ADR-0008)
│   │   │   └── usage.py           # Usage, timings, cost from the price table
│   │   │
│   │   ├── tutor/                 # The Tutor, Researcher and Visualizer, built on services/agent
│   │   │   ├── specs.py           # Tutor, Researcher and Visualizer AgentSpecs
│   │   │   ├── tools/             # search_sources, research, visualize, ask_quiz, mark_explained
│   │   │   ├── visuals.py         # A Visual: submit_visual input, the framed page (CSP + base styles)
│   │   │   ├── context.py         # The context message: Concepts, Mastery, Source titles
│   │   │   └── turn.py            # One Tutor turn: recovery, context message, loop, persistence, events
│   │   │
│   │   ├── learning/              # Code-owned state (ADR-0006). Never imports services/tutor.
│   │   │   ├── concepts.py        # Concept key normalization (pure)
│   │   │   ├── mastery.py         # Mastery state machine (pure)
│   │   │   ├── quiz.py            # Pending Quiz, answer-key grading, resume in one Unit of Work
│   │   │   ├── grader.py          # Grader AgentSpec; starts Grader runs for free-text answers
│   │   │   └── evidence.py        # Drops Grader quotes not found in its retrieved chunks
│   │   │
│   │   └── rag/                   # Imports nothing from services/tutor or services/learning
│   │       ├── ingestion.py       # Background ingestion, status, sha256 dedupe, wait until queryable
│   │       ├── chunker.py         # Heading-aware chunking (pure)
│   │       ├── retrieval.py       # dense / hybrid switch, reranker switch (Strategy)
│   │       ├── fusion.py          # Reciprocal rank fusion (pure)
│   │       ├── quotes.py          # Quote matcher, shared by evidence checks and the evals (pure)
│   │       └── reindex.py
│   │
│   ├── clients/                   # One production implementation per port; each has a fake in tests/fakes
│   │   ├── anthropic_model.py     # ModelClient
│   │   ├── replay_model.py        # ModelClient for demo mode
│   │   ├── openai_embedder.py     # Embedder
│   │   ├── pinecone_store.py      # VectorStore
│   │   ├── langfuse_tracer.py     # Tracer (ADR-0008)
│   │   ├── pinecone_reranker.py   # Reranker
│   │   └── pymupdf_extractor.py   # Extractor
│   │
│   ├── prompts/                   # tutor.md, researcher.md, grader.md, visualizer.md
│   ├── utils/                     # Helpers with no domain knowledge (hashing, clock, ids)
│   └── static/                    # Vanilla-JS UI, no build step, served by FastAPI
│
├── demo/                          # Committed fixture database of recorded Conversations
├── evals/
│   ├── goldens/                   # retrieval.jsonl, grading.jsonl, routing.jsonl (+ README)
│   ├── corpus/                    # Openly licensed PDFs, licence recorded
│   ├── experiments/               # One runner per experiment
│   ├── results/                   # Committed result tables per reported run
│   ├── analysis/                  # The author's failure analyses
│   └── runs/                      # Raw per-run output (gitignored)
├── tests/
│   ├── fakes/                     # One fake per port
│   ├── api/                       # Seam 1: real app through the container, fakes at the ports
│   ├── contracts/                 # Seam 2: one suite per port, fake and real client
│   ├── unit/                      # Seam 3: pure functions with input tables
│   └── browser/                   # The real app served to headless Chromium (Playwright)
├── data/                          # tutor.db and uploaded PDFs (gitignored)
└── docs/
```

## Dependency rules

Dependencies run one way:

```
api ──▶ services ──▶ repositories ──▶ models
 │         │
 └──▶ schemas      everything ──▶ core, utils
```

Inside `services/`:

```
tutor ──▶ learning ──▶ agent
  │          │
  └──▶ rag ◀─┘
```

- `api/` calls services and returns schemas. It never imports `repositories/` or `models/`, and never returns an ORM entity.
- `services/` never imports `fastapi`. Services get repositories and clients through the container, typed against `core/ports.py`.
- Only `repositories/` (and the FTS5 setup in `core/database.py`) runs SQL. `models/` only declares tables.
- Nothing imports `clients/` except `core/container.py`. That is what lets tests and demo mode swap them.
- `services/agent/` imports nothing from the other services. It could be lifted into its own package.
- `services/learning/` never imports `services/tutor/`. That is why the Grader lives in `services/learning/grader.py` and not beside the Tutor and Researcher: the app starts the Grader, so the Tutor must not own it (ADR-0006).
- `services/rag/` imports nothing from `services/tutor/` or `services/learning/`.
- Pure functions (concepts, mastery, chunker, fusion, quotes) do no I/O, so Seam 3 tests them directly.

## Where the design patterns live

| Pattern | Location |
|---|---|
| Ports and adapters | `core/ports.py`, `clients/` |
| Factory | `core/container.py` |
| Strategy | `services/rag/retrieval.py` (mode, reranker); live vs replay `ModelClient` |
| Command + Registry | `services/agent/tool.py`, `services/tutor/tools/` |
| Specification object | `services/agent/spec.py` |
| Agent-as-tool | `services/agent/subagent.py`, `services/tutor/tools/research.py` |
| Observer | `services/agent/events.py` |
| Repository + Unit of Work | `repositories/`, `core/database.py` |
| State machine | `services/learning/mastery.py` |

## Decisions in this layout

- The FastAPI template layers, so a reviewer finds things where they expect them. `services/` is split into four packages rather than flat files because the import rules between the agent runtime, the Tutor, learning and RAG are part of the design (ADR-0006), and flat files would hide them.
- Adapters live in `clients/`, the usual template name for code that talks to outside services. They implement the ports in `core/ports.py`.
- SQLAlchemy 2.0 with `AsyncSession` over aiosqlite: one SQLite file, async all the way, explicit transactions. Content blocks are stored in JSON columns exactly as the API returned them (ADR-0002). FTS5 uses raw SQL through SQLAlchemy because the ORM has no FTS support.
- Prompts are files in `prompts/`, so prompt changes show up as clean diffs and an eval run can record the prompt version.
