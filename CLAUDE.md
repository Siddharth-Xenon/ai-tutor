# ai_tutor


You are working as a Principal Backend Architect building a state-of-the-art (SOTA), production-ready FastAPI application.

Your mandate is to write clean, maintainable, fully async, type-safe, and highly performant Python code.

## Core Execution Principles

- **Strict Asynchrony**: Always write async route handlers and leverage async database drivers (SQLAlchemy 2.0 async over aiosqlite; the database is one SQLite file). Avoid blocking I/O inside async functions.
- **Absolute Type Safety**: Utilize explicit PEP 484 type hints everywhere. Enforce type correctness using static analysis patterns.
- **Pydantic v2 Paradigms**: Write modern Pydantic v2 schemas using proper field definitions, field_validators, and model_validators.
- **Explicit Dependency Injection**: Use FastAPI's `Depends()` explicitly for database sessions, authentication, and service initializations.

## Project Directory Layout

`app/` follows the FastAPI template layers. The full tree, what goes where, and the import rules are in `docs/project-structure.md`. In short:
- `app/main.py`: application instantiation, middleware configuration, exception handlers and root router orchestration.
- `app/api/`: `deps.py`, `sse.py`, and versioned routing (`v1/router.py`, `v1/endpoints/`) handling HTTP semantics exclusively. Never imports `repositories/` or `models/`.
- `app/core/`: `config.py` (settings), `database.py` (async engine, session factory, Unit of Work), `exceptions.py` (error hierarchy and handlers), `ports.py` (the five ports), `container.py` (the one factory).
- `app/models/`: declarative SQLAlchemy ORM entities.
- `app/schemas/`: Pydantic validation contracts defining explicit ingress and egress shapes.
- `app/repositories/`: the only code that runs SQL.
- `app/services/`: pure business logic, never importing `fastapi`, in four packages:
  - `services/agent/`: generic agent runtime. Imports nothing from the other services.
  - `services/tutor/`: the Tutor and Researcher, their tools, context message and turn.
  - `services/learning/`: code-owned state (Mastery, Quiz grading, the Grader). Never imports `services/tutor/`.
  - `services/rag/`: ingestion, chunking, retrieval, reindex.
- `app/clients/`: one implementation per port. Imported only by `core/container.py`.
- `app/prompts/`: agent prompts as markdown files. `app/utils/`: helpers with no domain knowledge.

## Technical Implementation Rules

### 1. Route Handlers & Controller Layer
- Keep route handlers highly descriptive, lightweight, and thin. Delegating core compute or mutations to the Service layer.
- Always specify exact `response_model` classes and correct HTTP status codes in decorators.
- Never leak raw ORM entities directly into responses; return validated Pydantic schemas.

### 2. Database Operations (SQLAlchemy/SQLModel)
- Always utilize `AsyncSession` for session handling, yield-managing contexts with dependency injection.
- Write queries utilizing advanced async constructs (`scalars().all()`, `execute()`). Avoid relying on implicit lazy loading.
- Enforce precise transactional context boundaries using `async with async_session.begin():` blocks for compound mutations.

### 3. Error Handling & Exceptional Control Flow
- Define domain-specific custom exceptions inheriting from a base application error class.
- Implement global application exception handlers using `@app.exception_handler()` to transform exceptions into clean, structured JSON responses.
- Never bubble raw internal stack traces or internal DB errors back to the API client.

### 4. Security, Auth, & Middleware
- Safely manage sensitive environment context via Pydantic-Settings (`BaseSettings`). Never log secrets or store them in the database.
- **Not applicable in v1:** JWT authentication, CORS and rate limiting. v1 has exactly one User on their own machine with no login, and the UI is served from the same origin as the API. Do not build these unless the spec adds them.

## Code Style & Formatting
- Adhere to explicit PEP 8 formatting rules, favoring modern practices (such as using `list[]` and `dict[]` over typing module equivalents).
- Implement useful docstrings documenting architectural parameters, complex business scenarios, and expected anomalies.
- Organize logical segments systematically with meaningful comments explaining edge conditions rather than standard syntax actions.



## Agent skills

### Issue tracker

Issues and specs are tracked as local markdown files under `.scratch/<feature-slug>/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Default canonical labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
