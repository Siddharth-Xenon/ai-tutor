---
status: amended by ADR-0006
---

# The Tutor orchestrates specialist Subagents through tools

> Amended by [ADR-0006](0006-app-owns-grading-and-mastery.md): the Grader is started by the app when the User answers a Quiz, not by a Tutor tool, and `grade_answer` no longer exists. The Researcher is still a Tutor tool. The text below is the original decision.
>
> Since [ADR-0007](0007-deepseek-through-the-anthropic-api.md), Subagent models default to DeepSeek, not `claude-opus-5-5`: `grader_model` and `researcher_model` are `deepseek-v4-pro` in `app/core/config.py`.

The Tutor stays the only agent that talks to the User. It delegates focused work to **Subagents** through ordinary tools (`research`, `grade_answer`, and later `plan_path`). Each Subagent is a fresh `AgentLoop` built from its own `AgentSpec` (system prompt, tools, model, iteration cap). It starts with an empty context holding only the task brief, and its final result comes back as that tool call's `tool_result`. Several delegations in one response run in parallel.

We rejected a router or handoff design, where specialists take turns talking to the User. That would split one Conversation across agents with different prompts, which breaks the append-only replay that Opus 5.5 needs to keep its thinking (ADR-0002) and invalidates the prompt cache whenever the agent changes. It would also replace the Tutor's own choice of teaching moves with routing logic. Agents-as-tools keeps the single voice, the single history, the Quiz pause and the Learning Event rules intact, while isolating heavy reading (Researcher) and making grading independent of the agent that taught the material (Grader).

## Consequences

- Subagents are exactly one level deep. They never get `ask_quiz` (they cannot pause) and never get delegation tools.
- Each Subagent's transcript is stored separately (`agent_runs`), keyed by the parent `tool_use_id`, and shown as a nested Trace.
- Every delegation is a full extra agent loop, so it costs more tokens and latency. Each Subagent's model is set in config (default `claude-opus-5-5`), so cheaper models can be tried per role.
- The claim that isolation makes grading less biased is a hypothesis, not a given. Experiment 1 in the v1 spec tests it against grading inside the teaching Conversation.
