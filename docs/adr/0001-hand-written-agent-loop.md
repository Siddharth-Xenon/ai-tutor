---
status: accepted
---

# Hand-written agent loop instead of the SDK Tool Runner or Managed Agents

The Tutor's agent loop is our own `AgentLoop` on the Messages API (call → check `stop_reason` → run tools → append → repeat), not the Anthropic SDK's beta Tool Runner and not Managed Agents. This is a portfolio project whose point is to show the loop as designed code, and the Quiz flow needs the loop to suspend mid-turn on an `ask_quiz` tool call and resume in a later HTTP request with the User's graded answers as that call's `tool_result`, which fits a loop we own better than the runner's iterator. The SDK is still used for types, streaming and retries.

## Consequences

- We own the edge cases the runner would handle: `pause_turn` from server tools, `refusal` and `max_tokens` stop reasons, returning all parallel tool results in a single user-role message, and appending each response's content unchanged.
- Opus 5.5 checks that history is append-only, so the loop must never rewrite earlier messages, or the thinking blocks are lost (ADR-0002).
- We also own recovery: a run interrupted by Stop, a disconnect or a crash leaves `tool_use` blocks with no result, so every run starts by giving each of them an `is_error` result ("tail repair").
- The same loop runs every Subagent (ADR-0005), each configured by its own `AgentSpec`.
