---
status: amended by ADR-0009
---

# Run on DeepSeek through its Anthropic-compatible endpoint

Every agent runs on DeepSeek, reached through DeepSeek's Anthropic-compatible Messages endpoint (`https://api.deepseek.com/anthropic`) with the official Anthropic SDK. The defaults in `app/core/config.py` are `deepseek-flash` for the Tutor (`tutor_model`) and `deepseek-v4-pro` for the Grader and the Researcher (`grader_model`, `researcher_model`). There is no DeepSeek-specific client: the one `ModelClient` adapter (`app/clients/anthropic_model.py`) speaks the Anthropic Messages format, and `model_base_url` and the model names in `app/core/config.py`, plus the `ANTHROPIC_API_KEY` credential in `.env`, pick the provider. Going back to Claude means setting `model_base_url` to `https://api.anthropic.com`, the model names (including `grader_cheap_model`) to Claude models, and `grader_force_tool` to false, and putting a Claude key in `.env`; no adapter code changes. (Only credentials are read from the environment.)

We chose this over a second adapter on DeepSeek's OpenAI-format endpoint because the Anthropic format keeps ADR-0002 intact. Messages are still stored as Anthropic-shaped content blocks (`text`, `thinking`, `tool_use`, `tool_result`), and they replay unchanged on either provider's format.

## Consequences

- **No server-side refusal fallback.** DeepSeek does not support `fallbacks`, so it is behind the `refusal_fallback` setting (off by default). A `refusal` stop reason still ends the turn with a notice, as the spec's failure table says: `AgentLoop` emits "The model declined to continue this reply." and runs no tool from that response, and a Subagent run that ends this way is stored as `refused` (`services/agent/loop.py`, tested in `tests/api/test_tool_loop.py`).
- **Only the Grader forces a tool.** The Grader answers through `submit_grade`, and `tool_choice` forces it because DeepSeek honours a forced tool with thinking on (spike 05, Q2c) and ignores `output_config.format`. Claude rejects a forced `tool_choice` with thinking on, so `grader_force_tool` must be false on Anthropic; the prompt still demands the call. The Tutor and the Researcher never set `tool_choice`: they choose their own tools.
- **Caching is the provider's.** DeepSeek ignores `cache_control` and caches prefixes automatically. The request still marks the system prompt for caching, so the same request works on Anthropic. `cache_read_input_tokens` is still reported, so cache-hit rates stay measurable. Cache writes are not billed.
- **Thinking.** `adaptive` is treated as `enabled`, and `output_config.effort` is honoured. DeepSeek does not document `display: "summarized"`. Its thinking blocks are DeepSeek's own and only replay on DeepSeek, so a Conversation should not switch provider part-way through.
- **Costs are upper bounds.** The price table holds DeepSeek's peak rates. Off-peak requests cost half.
- **Gaps for later tickets.** DeepSeek's Anthropic endpoint does not support `search_result` blocks (citations for `search_sources`, ticket 16) and ignores `citations` on text. It offers web search through its own server tools, not Anthropic's `web_search_20260209` (ticket 07). Each of those tickets must choose between a DeepSeek-native shape and running that agent on Claude, and record the choice. Web search is settled by [ADR-0009](0009-web-search-stays-on-deepseek.md): it stays on DeepSeek with Anthropic's tool shape.
- **Experiments.** Model comparisons in the evals (for example, the Grader's model tier) now compare DeepSeek models unless the run's config points at Claude. Experiment 1's cheaper tier is `grader_cheap_model` (`deepseek-flash`).
