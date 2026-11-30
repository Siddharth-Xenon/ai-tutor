---
status: accepted
---

# Trace to Langfuse through a sixth port, with explicit span handles

Every Tutor turn is traced to Langfuse (Python SDK `langfuse==5.2.0`) when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are both set. Without them, and always in demo mode, the container wires `NoopTracer` and nothing leaves the machine. Tracing sits behind a `Tracer` port in `core/ports.py`. Its one adapter is `clients/langfuse_tracer.py`, so `services/` never imports Langfuse, and the import-linter contracts stay as they are. The agent runtime records the spans itself: `AgentLoop`, `SubagentRunner` and `TutorTurn`. No SDK auto-instrumentation is used.

We chose Langfuse over LangSmith because the agent loop is hand-written (ADR-0001), not LangChain. Langfuse also has a free cloud tier, which keeps the app Docker-free. It can be self-hosted later, and its datasets and scores fit the eval harness in `evals/`.

## Why a port and not an integration

Langfuse's own best practice is to prefer a framework integration. Here the integration would be OpenTelemetry instrumentation of the Anthropic SDK. We decided against it:

- **It would see HTTP calls, not agents.** It cannot tell a Tutor request from a Grader request, nest a Researcher under the Tutor that called it, or mark a tool call as a `retriever`.
- **It would price DeepSeek wrongly or not at all (ADR-0007).** Langfuse prices by model name, and `deepseek-flash` behind the Anthropic endpoint matches nothing. The loop already computes cost from the app's price table, so that figure is sent as `cost_details`. The dashboard then matches the `cost_usd` stored in SQLite exactly.
- **Ambient context breaks in async generators.** The SDK parents spans through OpenTelemetry context. Agent runs are async generators consumed by an SSE response, and a context set inside a generator leaks across its `yield`s into the consumer. The port therefore passes **explicit span handles**: `Span.child(...)` maps to `start_observation` on the parent observation. The one ambient value is our own `current_span` ContextVar. The loop sets it only inside each tool's task, so a Subagent started by a tool finds its parent.

## Trace shape

These choices follow the Langfuse agent skill (`.claude/skills/langfuse`) and <https://langfuse.com/docs/observability/best-practices>, as fetched on 2026-11-30.

- **One trace per turn, one session per Conversation.** Root names are `tutor-turn`, `retry-turn` and `answer-quiz`, and `session_id` is the Conversation id. The root's input is the User's message, or the Quiz answers. Its output is `{ended, text}`, where `text` is the reply.
- **Agents.** Each run is an `agent` observation (`tutor`, `researcher`, `grader`). Inside it, every model request is its own `generate-response` generation, interleaved with the tool calls it requested, each as a sibling of that generation. We never record one generation for the whole loop.
- **Generations.** A generation's input is the role-labelled history the model saw, system prompt first. Its output is the response's content blocks, thinking included. It also records the model, usage (`input`, `output` and both cache buckets), our cost, the time to first token (`completion_start_time`) and the stop reason.
- **Tools.** A tool span takes the most specific type the tool declares (`trace_kind`). `search_sources` is a `retriever`. `research` declares `None`, so it gets no span of its own: the Researcher's `agent` observation stands in its place, rather than a duplicate tool and agent node for one dispatch. Grader runs nest under the `answer-quiz` root.
- **Names stay stable,** with no ids or model names in them. Run-specific values such as `tool_use_id` go in metadata.
- **Environment.** `langfuse_environment` (`development` by default) keeps local traces apart from any other deployment.

## Consequences

- **Tracing never fails a turn.** Port methods are synchronous and must not block or raise. The adapter logs any SDK error and falls back to a dead span. The SDK exports on a background thread, and app shutdown calls `Tracer.shutdown()` through `asyncio.to_thread` to flush. Scripts that drive the app in-process enter its lifespan themselves (`scripts/record_demo.py` does), so they flush the same way.
- **Conversation content leaves the machine** when tracing is on: User messages, retrieved passages and model output. That is the point of tracing, and v1 has a single local User, so nothing is masked. Turn tracing off by removing the keys.
- **Tests never reach Langfuse.** The API test client injects a `RecordingTracer`, so keys exported in the shell are ignored. The adapter is tested against an in-memory OpenTelemetry exporter (`tests/contracts/test_langfuse_tracer.py`). Langfuse keeps one client per public key, so each of those tests uses a fresh key.
- **Not traced:** ingestion and reindexing (no model calls), and the eval harness's own `AgentLoop`s. The latter get a tracer only if an experiment passes one.
- **Next:** link eval runs to Langfuse datasets and scores, and record Quiz grades as scores on the trace that produced them.
