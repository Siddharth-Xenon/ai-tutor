# Project structure

`app/` follows the standard FastAPI template layers: `api/`, `core/`, `models/`, `schemas/`, `services/`, plus `repositories/`, `clients/`, `prompts/` and `utils/`. The business logic inside `services/` is split into four packages (agent runtime, tutor, learning, RAG) so the boundaries the design depends on stay visible. Vocabulary follows [GLOSSARY.md](../GLOSSARY.md).

```
ai_tutor/
├── app/
│   ├── __main__.py                # `python -m app` [serve | init | reindex | demo]
│   ├── main.py                    # create_app(), create_demo_app(): lifespan, exception handlers, router, static UI
│   │
│   ├── api/                       # HTTP semantics only: no business logic, no SQL
│   │   ├── deps.py                # Depends() providers: services from the container on app.state
│   │   ├── sse.py                 # SSE encoding of run events
│   │   └── v1/
│   │       ├── router.py          # Includes every endpoint router under /api/v1
│   │       └── endpoints/
│   │           ├── conversations.py  # Create, list, reopen; send a message, retry, answer a Quiz (SSE)
│   │           ├── sources.py     # Upload a PDF (202, ingested in the background), list
│   │           └── demo.py        # Whether demo mode is on; start a playback
│   │
│   ├── core/                      # Application-wide configuration and wiring
│   │   ├── config.py              # Pydantic-Settings: credentials from .env, every other setting a code default
│   │   ├── database.py            # Async engine (aiosqlite), session factory, Unit of Work
│   │   ├── exceptions.py          # AppError hierarchy (e.g. QuizPendingError → 409); pure Python
│   │   ├── exception_handlers.py  # Global handlers: AppError → structured JSON, anything else → 500
│   │   ├── ports.py               # The six ports: ModelClient, Embedder, VectorStore, Reranker, Extractor, Tracer (+ NoopSpan)
│   │   └── container.py           # The one factory: wires clients, repositories and services, live or demo mode
│   │
│   ├── models/                    # SQLAlchemy ORM entities, one file per table group
│   │   ├── conversation.py        # Conversation, Message (content blocks as JSON, usage beside them), ReplyNotice
│   │   ├── agent_run.py           # AgentRun (Researcher, Grader and Visualizer runs)
│   │   ├── quiz.py                # PendingQuiz: a Tutor run paused on ask_quiz
│   │   ├── concept.py             # Concept (with its Mastery), LearningEvent
│   │   └── source.py              # Source, Chunk
│   │
│   ├── schemas/                   # Pydantic v2 ingress and egress shapes
│   │   ├── conversation.py
│   │   ├── quiz.py                # A pending Quiz as the browser sees it: never its answer key
│   │   ├── source.py
│   │   ├── demo.py
│   │   └── events.py              # SSE event shapes
│   │
│   ├── repositories/              # The only code that runs SQL, one per table group
│   │   ├── conversations.py       # Conversations, Messages, ReplyNotices
│   │   ├── agent_runs.py
│   │   ├── quizzes.py             # Pending Quizzes
│   │   ├── concepts.py            # Concepts and Learning Events
│   │   └── sources.py             # Sources and Chunks
│   │
│   ├── services/                  # Business logic. Never imports fastapi.
│   │   ├── agent/                 # Generic agent runtime. Imports nothing from the other services.
│   │   │   ├── loop.py            # AgentLoop: stop reasons, concurrent tools, caps, pause and final tools, notices
│   │   │   ├── spec.py            # AgentSpec: prompt, tools, model, effort, caps, pause/final tool, tool_choice
│   │   │   ├── tool.py            # Tool interface + registry (Command + Registry), input validation, trace kind
│   │   │   ├── calls.py           # current_call: what a running tool sees of its call; the AgentRunStore port
│   │   │   ├── subagent.py        # SubagentRunner: an AgentSpec run as a stored child run (ADR-0005)
│   │   │   ├── repair.py          # Tail repair: is_error results for calls an interruption left unanswered
│   │   │   ├── events.py          # Run events tagged with run_id (Observer)
│   │   │   ├── recording.py       # Stored transcripts read back as responses and tool results (demo playback)
│   │   │   ├── replay.py          # RecordedTool: a tool that answers from the recording
│   │   │   ├── tracing.py         # NoopTracer, current_span, run summaries for spans (ADR-0008)
│   │   │   └── usage.py           # Usage, timings, cost from the price table
│   │   │
│   │   ├── tutor/                 # The Tutor, Researcher and Visualizer, built on services/agent
│   │   │   ├── specs.py           # Tutor, Researcher and Visualizer AgentSpecs (web search included, ADR-0009)
│   │   │   ├── tools/             # search_sources.py, research.py, visualize.py, mark_explained.py
│   │   │   ├── quiz.py            # ask_quiz (the pause tool) and the answer-key redaction while a Quiz is pending
│   │   │   ├── visuals.py         # A Visual: submit_visual input, the framed page (CSP + base styles), one per reply
│   │   │   ├── context.py         # The context message: Concepts, Mastery, Source titles; folded into a user turn
│   │   │   ├── turn.py            # TutorTurn: send, retry, answer a Quiz; tail repair, context, loop, persistence
│   │   │   ├── conversations.py   # Create, list and reopen Conversations; group stored rows into replies for the Trace
│   │   │   └── demo.py            # DemoService: the fixture's Conversations as a recording and a playback script
│   │   │
│   │   ├── learning/              # Code-owned state (ADR-0006). Never imports services/tutor.
│   │   │   ├── concepts.py        # Concept key normalization (pure)
│   │   │   ├── mastery.py         # Mastery state machine (pure)
│   │   │   ├── explained.py       # mark_explained's effect: unseen → introduced, nothing more
│   │   │   ├── quiz.py            # AskQuizInput; answer-key grading, Learning Events, the resume message
│   │   │   └── grader.py          # Grader AgentSpec, brief and runs for free-text answers (forced submit_grade)
│   │   │
│   │   └── rag/                   # Imports nothing from services/tutor or services/learning
│   │       ├── ingestion.py       # Background ingestion, status, sha256 dedupe, re-chunking outdated Sources
│   │       ├── chunker.py         # Heading-aware chunking (pure), CHUNKER_VERSION
│   │       ├── indexing.py        # LibraryIndex (embed, upsert, wait until queryable); ReindexService (init, reindex)
│   │       └── retrieval.py       # Dense retrieval: N candidates from Pinecone (retrieval_top_n), keep k, Chunks from SQLite
│   │
│   ├── clients/                   # One implementation per port; tests swap in the fakes in tests/fakes
│   │   ├── anthropic_model.py     # ModelClient (DeepSeek's Anthropic-compatible endpoint by default, ADR-0007)
│   │   ├── replay_model.py        # ModelClient for demo mode: streams recorded responses
│   │   ├── openai_embedder.py     # Embedder
│   │   ├── pinecone_store.py      # VectorStore
│   │   ├── demo_library.py        # Embedder and VectorStore for demo mode: refuse every call
│   │   ├── langfuse_tracer.py     # Tracer (ADR-0008)
│   │   └── pymupdf_extractor.py   # Extractor
│   │
│   ├── prompts/                   # tutor.md, researcher.md, grader.md, visualizer.md
│   ├── utils/                     # Helpers with no domain knowledge
│   │   ├── clock.py               # utc_now(): the clock every stored timestamp reads
│   │   ├── counts.py              # add_counts(): sum counters such as token usage
│   │   ├── html_syntax.py         # check_html_syntax(): tree-sitter HTML and inline-JS syntax errors
│   │   ├── prompts.py             # load_prompt()
│   │   └── shield.py              # finish_shielded(): writes that must land while their caller is cancelled
│   └── static/                    # Vanilla-JS UI (index.html, app.js, style.css), no build step, served by FastAPI
│
├── demo/                          # Committed fixture database of recorded Conversations (fixture.db)
├── evals/
│   ├── harness.py                 # Datasets, run workspaces and run records
│   ├── stats.py                   # Bootstrap intervals and paired comparisons (pure)
│   ├── goldens/                   # grading.jsonl (+ README)
│   ├── experiments/               # One runner per experiment: grading.py (Experiment 1)
│   ├── corpus/                    # Openly licensed PDFs, licence recorded
│   ├── results/                   # Committed result tables per reported run
│   ├── analysis/                  # The author's failure analyses
│   └── runs/                      # Raw per-run output (gitignored)
├── scripts/
│   ├── record_demo.py             # Records demo/fixture.db with the real adapters (needs keys)
│   └── spikes/                    # Throwaway API probes, written up in docs/spikes/
├── tests/
│   ├── fakes/                     # Fakes for the ports: model, vectors (Embedder + VectorStore), extractor, tracer
│   ├── api/                       # Seam 1: real app through the container, fakes at the ports
│   ├── contracts/                 # Seam 2: one suite per port, fake and real client (real ones marked integration)
│   ├── unit/                      # Seam 3: pure functions with input tables
│   └── browser/                   # The real app served to headless Chromium (Playwright, marker browser)
├── data/                          # tutor.db, demo.db and uploaded PDFs (gitignored)
└── docs/                          # adr/, spikes/, agents/ and this file
```

A few things the tree cannot show:

- `Reranker` is declared in `core/ports.py` but has no adapter, fake or config switch yet, so retrieval is dense only.
- `python -m app reindex` first re-chunks every Source an older `CHUNKER_VERSION` cut, then re-embeds the Chunks whose vector hash changed or is missing, then deletes vectors whose Chunk no longer exists.
- Demo mode is read-only. Its `Embedder` and `VectorStore` refuse every call, so uploads and `reindex` raise `DemoReadOnlyError` and the real Pinecone index is never touched. Playback answers `search_sources` from the recording.
- Each reply's Trace is rebuilt from stored rows: the messages (including the context message, stored with role `system`), the agent runs, and the `reply_notices` table for endings no message records (Stop, a disconnect, the tool-round cap). The live stream sends the same facts, including a `context_message` event, so a reload shows what the live view showed.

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

These are the directions allowed. `learning` does not use `rag` yet: the Grader has no Source search.

- `api/` calls services and returns schemas. It never imports `repositories/` or `models/`, and never returns an ORM entity.
- `services/` never imports `fastapi`. Services get repositories and clients through the container, typed against `core/ports.py`.
- Only `repositories/` runs SQL. `models/` only declares tables.
- Nothing imports `clients/` except `core/container.py`. That is what lets tests and demo mode swap them.
- `services/agent/` imports nothing from the other services. It could be lifted into its own package.
- `services/learning/` never imports `services/tutor/`. That is why the Grader lives in `services/learning/grader.py` and not beside the Tutor and Researcher: the app starts the Grader, so the Tutor must not own it (ADR-0006). For the same reason the Quiz is split: `tutor/quiz.py` holds the `ask_quiz` tool and its redaction, `learning/quiz.py` its input model and the grading.
- `services/rag/` imports nothing from `services/tutor/` or `services/learning/`.
- Pure functions (concepts, mastery, chunker, the recording's keys) do no I/O, so Seam 3 tests them directly.

`pyproject.toml` enforces these rules with import-linter contracts; CI runs `lint-imports`.

## Where the design patterns live

| Pattern | Location |
|---|---|
| Ports and adapters | `core/ports.py`, `clients/` |
| Factory | `core/container.py` |
| Strategy | live vs replay `ModelClient`; real vs demo `Embedder` and `VectorStore` (`core/container.py`) |
| Command + Registry | `services/agent/tool.py`, `services/tutor/tools/`, `services/tutor/quiz.py` |
| Specification object | `services/agent/spec.py` |
| Agent-as-tool | `services/agent/subagent.py`, `services/tutor/tools/research.py` |
| Observer | `services/agent/events.py` |
| Repository + Unit of Work | `repositories/`, `core/database.py` |
| State machine | `services/learning/mastery.py` |

## Decisions in this layout

- The FastAPI template layers, so a reviewer finds things where they expect them. `services/` is split into four packages rather than flat files because the import rules between the agent runtime, the Tutor, learning and RAG are part of the design (ADR-0006), and flat files would hide them.
- Adapters live in `clients/`, the usual template name for code that talks to outside services. They implement the ports in `core/ports.py`.
- SQLAlchemy 2.0 with `AsyncSession` over aiosqlite: one SQLite file, async all the way, explicit transactions. Content blocks are stored in JSON columns as the API returned them (ADR-0002).
- Every stored timestamp comes from `utils/clock.py`'s `utc_now()`, rather than a `_now()` helper copied into each model file.
- Only credentials come from the environment (`.env`, names listed in `.env.example`). Every other setting is a code default in `core/config.py`, and an environment variable for any other name is ignored.
- Prompts are files in `prompts/`, so prompt changes show up as clean diffs and an eval run can record the prompt version.
