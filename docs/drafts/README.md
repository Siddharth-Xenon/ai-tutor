<!-- DRAFT for the repo-root README.md. Links are written relative to the repo root. Setup instructions live in a separate doc. -->

<a id="top"></a>

# ai-tutor

**A multi-agent AI system built to stay correct when things go wrong.**

An AI tutor where an orchestrator agent teaches, delegates research to one subagent and grading to another, searches your PDFs, and stops mid-thought to quiz you. Underneath it is a framework-free agent loop I designed for the failures demos usually skip: crashes, disconnects, provider quirks and models that get things wrong.

> The tutoring theme is only a vehicle for the agent engineering. It is not serious pedagogy.

## The 30-second version

- **Human-in-the-loop:** the Tutor's `ask_quiz` tool suspends the agent until the user answers an in-chat quiz
- **Multi-agent orchestration:** the Tutor delegates to a Researcher subagent; the app starts a Grader subagent for free-text answers
- **Sandboxed code generation:** the Tutor's `visualize` tool has a Visualizer subagent write an interactive page, syntax-checked before it runs in an isolated frame
- **Crash-safe agent loop:** every Tutor and subagent run repairs tool calls left unfinished by a stop, disconnect or crash
- **Fail-closed LLM grading:** quiz answers are graded by code or the Grader, never the Tutor, before learning progress changes
- **RAG with page-level citations:** the Tutor's `search_sources` tool searches the user's uploaded PDFs and cites the page
- **LLM eval suite:** experiments on Grader accuracy, retrieval configuration and the Tutor's search decisions *(results in progress)*
- **Agent observability:** each Tutor turn is a Langfuse trace with subagents nested; cost per step shows in the chat UI
- **Guardrailed AI-assisted development:** Claude Code hooks on every edit and before every finish; CI on every PR

**Skills:** agentic AI · multi-agent orchestration · RAG · LLM evaluation · observability (Langfuse) · Python async / FastAPI · system design · AI-assisted development with Claude Code

---

## Architecture

```mermaid
flowchart TB
    UI["Browser UI"] <-->|"HTTP + SSE stream"| API["FastAPI routes"]

    subgraph AGENTS["Agents (one custom agent loop)"]
        TUTOR["Tutor<br/>orchestrator"]
        RES["Researcher<br/>subagent"]
        GRADER["Grader<br/>subagent"]
        VIS["Visualizer<br/>subagent"]
    end

    API -->|"user message"| TUTOR
    TUTOR -->|"research tool"| RES
    TUTOR -->|"visualize tool"| VIS
    VIS -->|"HTML: sandboxed iframe"| UI
    TUTOR -->|"ask_quiz: run pauses"| DB
    API -->|"quiz answer: code starts grading"| GRADER
    GRADER -->|"verdict"| MASTERY["Mastery state machine<br/>(code only)"]
    MASTERY --> DB

    TUTOR -->|"search_sources"| RAG["RAG<br/>ingest · chunk · retrieve"]
    RES --> RAG
    GRADER --> RAG
    RAG --> DB[("SQLite<br/>messages · quizzes · mastery · chunks")]

    subgraph PORTS["Ports → adapters"]
        MODEL["Model<br/>DeepSeek via Anthropic SDK"]
        EMB["Embeddings<br/>OpenAI"]
        VEC["Vector store<br/>Pinecone"]
        PDF["PDF extraction<br/>PyMuPDF"]
        TRACE["Tracing<br/>Langfuse"]
    end

    TUTOR & RES & GRADER & VIS -.-> MODEL
    TUTOR & RES & GRADER & VIS -.-> TRACE
    RAG -.-> EMB & VEC & PDF
```

The Tutor is the only agent that talks to the user. Subagents run in fresh contexts and never write state. Every external service sits behind a port, so tests, demo mode and production differ only in which adapters are wired in.

---

## Deep dives

Pick whatever interests you. Each section opens with one line and expands for the detail.

| Topic | One line |
|---|---|
| [Agent loop](#agent-loop) | A custom loop that can pause on a tool call and resume in a later HTTP request |
| [Visualizer](#visualizer) | Running model-written code in the browser without letting it reach anything |
| [Observability](#observability) | Agent-aware traces and per-call cost, without putting tracing on the critical path |
| [Reliability](#reliability) | Three failure modes most agent apps get wrong, and how this one handles them |
| [Evaluation](#evaluation) | Three experiments, each settling one design decision |
| [Built with Claude Code](#claude-code) | How I made AI-written code trustworthy |
| [Limits and what's next](#next) | What's missing, and how this scales to production |

---

<a id="agent-loop"></a>

## Agent loop

**A custom agent loop on the raw Messages API. An orchestrator delegates to subagents, and a tool call can pause the whole run until a human answers.**

<details>
<summary>Read more: 4 design decisions</summary>

#### 1. Framework or own loop

- **Depends on:** whether the loop must suspend mid-turn and resume somewhere else.
- **Because:** the Quiz pauses the agent on a tool call, and the graded answers come back as that tool's result in a *different HTTP request*. Framework iterators don't model that.
- **So:** I own the loop on the raw Messages API, with every stop reason handled explicitly: tool use, `pause_turn`, `max_tokens`, `refusal`, parallel tool calls and round caps.

#### 2. Handoffs or agents-as-tools

- **Depends on:** whether the conversation must stay one unbroken history.
- **Because:** the reasoning model keeps its thinking only when history is replayed append-only, and the prompt cache breaks whenever the system prompt changes.
- **So:** the Tutor is the only agent that talks to the user. The Researcher and Grader run as tools, each in a fresh context with only its task brief, one level deep, with no tool that changes state.

#### 3. How to store messages

- **Depends on:** whether history must replay exactly as the model saw it.
- **Because:** rewriting history loses the model's reasoning, and the trace a user inspects must match what the model saw.
- **So:** the raw API content blocks are the only record. The trace is built from those rows, and a stored conversation doubles as a demo recording.

#### 4. Wiring external services

- **Depends on:** how many environments the same core must run in.
- **Because:** there are three: tests need fakes, demo mode needs a replayed model with no keys, and production needs the real services.
- **So:** everything external sits behind a port, and one factory picks the adapters. Seven [import-linter](pyproject.toml) contracts fail the build if a layer is crossed.

</details>

<a id="visualizer"></a>

## Visualizer

**When an idea is easier to see than to read, the Tutor asks a Visualizer subagent to write a small interactive page. It's model-written code, so it runs where it can't reach anything.**

<p align="center">
  <img src="docs/media/pythagores.png" alt="A Pythagorean theorem Visual inline in a Tutor reply, with sliders for the two leg lengths" width="80%">
</p>

<p align="center">
  <img src="docs/media/token_bucket.gif" alt="A token bucket Visual: requests drain the bucket while it refills at a fixed rate" width="80%">
</p>

<details>
<summary>Read more: 3 design decisions</summary>

#### 1. Where model-written code runs

- **Depends on:** what the generated code could reach.
- **Because:** the app has no login, so a script on the app's own origin could call any API route, including the ones that delete the user's files.
- **So:** every Visual renders in an `<iframe srcdoc sandbox="allow-scripts">` without `allow-same-origin`, which gives it an opaque origin with no access to the API, storage or the parent page. A CSP blocks every network load, and the app sends `frame-src 'none'` so a Visual can't navigate its frame elsewhere. A real-browser test proves the isolation.

#### 2. What the Tutor sees of a Visual

- **Depends on:** what each later turn pays for.
- **Because:** conversations replay append-only, so 10–50 KB of HTML in the Tutor's history would be paid for on every later turn and churn the prompt cache.
- **So:** the Tutor gets back only the Visual's title and a caption that names its controls, which is enough to walk the user through it. The HTML lives in the Visualizer's own stored run.

#### 3. How broken code is caught

- **Depends on:** whether checking a Visual should need a browser.
- **Because:** rendering in headless Chromium would catch more, but adds a heavy dependency to the app.
- **So:** the Visualizer has a `check_visual` tool that parses the page and every inline script with tree-sitter and reports syntax errors with line and column. It iterates until clean, and `submit_visual` rejects a page that fails the same check. Runtime errors are caught inside the frame and shown as a "this Visual broke" notice.

</details>

<a id="observability"></a>

## Observability

**Every Tutor turn is a trace that shows which agent did what, what it cost and how long it took. Tracing can never break a turn.**

<details>
<summary>Read more: what's recorded, 3 design decisions</summary>

#### What's recorded

| Level | Observation | Holds |
|---|---|---|
| Turn | One trace per user message or quiz answer, one session per conversation | User input and the final reply |
| Agent | One `agent` observation per Tutor, Researcher and Grader run, nested where it ran | The run's status |
| Model call | One `generation` per request, never one for the whole loop | Input history, output blocks with thinking, tokens incl. cache hits, cost, time to first token, stop reason |
| Tool | One span per tool call; `search_sources` is typed as a `retriever` | Tool input and result |

The same per-call numbers are stored beside each message in SQLite, so the in-app trace shows cost per agent run with no tracing service at all.

#### 1. Auto-instrumentation or own spans

- **Depends on:** what you need to see: HTTP calls or agents.
- **Because:** debugging needs to know which agent made which call, and OpenTelemetry's ambient context leaks across the async generators that feed the SSE stream.
- **So:** the loop emits its own Langfuse spans through a `Tracer` port, passing explicit parent handles instead of relying on ambient context.

#### 2. Where cost is computed

- **Depends on:** whether the tracing tool knows the model's price.
- **Because:** Langfuse prices by model name, and DeepSeek behind an Anthropic endpoint matches nothing.
- **So:** the loop computes cost from the app's own price table and sends it with each generation. The dashboard and the database report the same number.

#### 3. What happens when tracing fails

- **Depends on:** whether observability sits on the request's critical path.
- **Because:** a trace is for diagnosis, and the user's turn is the product.
- **So:** tracer calls never block or raise. On any SDK error the adapter logs and falls back to a dead span, and export runs on a background thread. Without keys, and always in demo mode and tests, a no-op tracer is wired in and nothing leaves the machine.

</details>

<a id="reliability"></a>

## Reliability

**Three failure modes that most agent apps get wrong, each with one defined outcome.**

<details>
<summary>Read more: 3 failure modes</summary>

#### 1. Interrupted tool calls break the conversation

- **Failure:** a stop, disconnect or crash after the model requests a tool leaves a call with no result, and the API rejects every later request.
- **Depends on:** what you do with a tool call whose result never arrived.
- **Because:** deleting it loses the model's reasoning, re-running it repeats side effects, and leaving it kills the conversation.
- **So:** *tail repair*. Before each run, any orphaned tool call gets an "interrupted" error result, and the model decides what to do next.

#### 2. Human-in-the-loop pauses that live in memory

- **Failure:** an agent waiting for input is held as an open coroutine, and a restart loses it.
- **Depends on:** where the pause lives.
- **Because:** the user may answer minutes later, after a restart, and grading, progress updates and resuming the agent must all happen or none must.
- **So:** the pause is saved in the database, and answering is a new request that resumes in **one transaction**. A crash leaves the quiz pending, never half-applied. The answer key stays hidden from the client until then.

#### 3. Failed or unverified model output changing state

- **Failure:** when the judge model fails, systems fall back to another model's opinion or store its claims unchecked.
- **Depends on:** what happens when the judge fails or is fooled.
- **Because:** learning progress is the product's only durable state, a false "correct" inflates it, and text in an uploaded PDF can try to inject instructions.
- **So:** fail closed. Code, not the Tutor, starts grading. A failed Grader leaves the answer ungraded and progress unchanged, and evidence it cites is dropped until code can verify it.

</details>

<a id="evaluation"></a>

## Evaluation

**Each design decision that could be wrong has an experiment, with labelled data and confidence intervals.**

<details>
<summary>Read more: 3 experiments</summary>

#### Experiments

| Experiment | Question it answers | Metrics |
|---|---|---|
| Grader accuracy | Can the Grader be trusted to change progress? Does isolating it from the teaching conversation reduce bias? | Agreement, Cohen's κ, false-accept and false-reject rate against my labels |
| Retrieval | Dense or hybrid search, with or without a reranker? | recall@5, MRR |
| Search routing | Does the Tutor search the user's PDFs when it should? | Precision, recall |

#### Rules every experiment follows

- Prompts are tuned on a dev split; scores come from a held-out test split.
- Every number carries a 95% bootstrap interval, and comparisons use a paired bootstrap.
- Model-judged runs are repeated to measure how much the verdicts vary.
- Results that go against the design are published.

#### Status

The harness and a 120-item grading set are built. Labelling and the runs are in progress, and the results will go here.

</details>

<a id="claude-code"></a>

## Built with Claude Code

**I built this with AI coding agents. The rules they work under are enforced by tools, not just written in a prompt.**

<details>
<summary>Read more: workflow, guardrails, safety</summary>

#### Workflow: [Matt Pocock's skills](https://github.com/mattpocock/skills)

The usual failure when coding with an agent is that it confidently builds the wrong thing. These small, composable skills fix that by settling alignment before any code and ending every change with checks. Each feature went through:

| Step | What happens | What it prevents |
|---|---|---|
| 1. Grill | The agent interviews me until every branch of the design is settled | Guessing at vague requirements |
| 2. Domain model | Terms go into a shared [GLOSSARY](GLOSSARY.md); each settled decision is written down | Invented names, relitigated decisions |
| 3. Spec → tickets | 29 thin, dependency-ordered tickets, each `ready-for-agent` or `ready-for-human` | Oversized changes; the AI labelling its own eval data |
| 4. Implement with TDD | One ticket at a time, red-green-refactor at agreed test seams | Untested code |
| 5. Two-axis review | Two fresh-context subagents check the repo's standards and the ticket, in parallel | The reviewer inheriting the implementer's assumptions |

#### Guardrails as hooks

| Hook | Runs | Does |
|---|---|---|
| [`ruff_on_edit.py`](.claude/hooks/ruff_on_edit.py) | After every edit | Formats and lints the file; what ruff can't fix goes back to the agent |
| [`check_on_stop.py`](.claude/hooks/check_on_stop.py) | Before the agent may finish | Runs strict type-checking and the architecture rules, and blocks until they pass. Blocks only the session that changed code, so parallel agents don't stall |

#### Safety

- Credentials live only in a gitignored `.env`.
- Tests never call real services.
- The agent's permissions are a narrow allowlist of commands.

#### CI as the backstop

On the first PR, changing the default model left two tests asserting the old name. The local hooks don't run tests; CI does, and it failed the PR on creation. The fix made the tests read the config instead of hardcoding it.

</details>

<a id="next"></a>

## Limits and what's next

**Honest gaps, and the path to production.**

<details>
<summary>Read more: limits, pedagogy evals, scaling</summary>

#### Known limits

- The pedagogy is a prompt; nothing yet measures whether a user actually learns.
- Two correct answers in a row count as mastery, even by guessing.
- Single user, running locally on SQLite.

#### Evals for teaching quality

- G-Eval-style rubric judges for teaching moves: did it check prior knowledge, pitch at the right level, correct the misconception?
- Each judge calibrated against human labels before it's trusted.
- Simulated students with known misconceptions, to score whole sessions end to end.
- Prompt changes gated on these evals in CI, like code changes are today.

#### Scaling to production

| Today | At scale | Why it's a contained change |
|---|---|---|
| SQLite | Postgres | Only the repository layer runs SQL |
| Single user | Auth, vector namespace per tenant | Namespaces already isolate eval runs |
| In-process ingestion | Job queue | Ingestion is already idempotent |
| One server | Stateless replicas | All agent state, including a paused quiz, is in the database |
| Provider retries | Token budgets, rate limits, provider failover | Cost is tracked per call; the provider is one adapter |

</details>

---

*Setup and demo mode are documented separately.*
