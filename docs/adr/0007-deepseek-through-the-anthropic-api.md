---
status: amended by ADR-0009
---

# Run on DeepSeek through its Anthropic-compatible endpoint

The Tutor's model is DeepSeek (`deepseek-v4-pro` by default), reached through DeepSeek's Anthropic-compatible Messages endpoint (`https://api.deepseek.com/anthropic`) with the official Anthropic SDK. There is no DeepSeek-specific client: the one `ModelClient` adapter (`app/clients/anthropic_model.py`) speaks the Anthropic Messages format, and `model_base_url` and `tutor_model` in `app/core/config.py`, plus the `ANTHROPIC_API_KEY` credential in `.env`, pick the provider. Going back to Claude means changing those two config defaults to `https://api.anthropic.com` and a Claude model, and putting a Claude key in `.env`; no adapter code changes. (Only credentials are read from the environment.)

We chose this over a second adapter on DeepSeek's OpenAI-format endpoint because the Anthropic format keeps ADR-0002 intact. Messages are still stored as Anthropic-shaped content blocks (`text`, `thinking`, `tool_use`, `tool_result`), and they replay unchanged on either provider's format.

## Consequences

- **No server-side refusal fallback.** DeepSeek does not support `fallbacks`, so it is behind `REFUSAL_FALLBACK` (off by default). A `refusal` stop reason still ends the turn with a notice, as the spec's failure table says.
- **Caching is the provider's.** DeepSeek ignores `cache_control` and caches prefixes automatically. The request still marks the system prompt for caching, so the same request works on Anthropic. `cache_read_input_tokens` is still reported, so cache-hit rates stay measurable. Cache writes are not billed.
- **Thinking.** `adaptive` is treated as `enabled`, and `output_config.effort` is honoured. DeepSeek does not document `display: "summarized"`. Its thinking blocks are DeepSeek's own and only replay on DeepSeek, so a Conversation should not switch provider part-way through.
- **Costs are upper bounds.** The price table holds DeepSeek's peak rates. Off-peak requests cost half.
- **Gaps for later tickets.** DeepSeek's Anthropic endpoint does not support `search_result` blocks (citations for `search_sources`, ticket 16) and ignores `citations` on text. It offers web search through its own server tools, not Anthropic's `web_search_20260209` (ticket 07). Each of those tickets must choose between a DeepSeek-native shape and running that agent on Claude, and record the choice.
- **Experiments.** Model comparisons in the evals (for example, the Grader's model tier) now compare DeepSeek models unless the run's config points at Claude.
