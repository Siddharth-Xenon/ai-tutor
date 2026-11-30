---
status: accepted
---

# Web search stays on DeepSeek, with the Anthropic tool shape

Amends [ADR-0007](0007-deepseek-through-the-anthropic-api.md).

ADR-0007 left ticket 07 to choose, for web search, between a DeepSeek-native tool shape and running the agent on Claude. We chose neither: the Tutor and the Researcher stay on DeepSeek and keep offering Anthropic's `web_search_20260209` server tool, exactly as `app/services/tutor/specs.py` sends it today. DeepSeek is the product's model provider; the Anthropic Messages format is only the wire format it is reached through, not a reason to move an agent to Claude. ADR-0007 expected DeepSeek's Anthropic endpoint to reject this tool, but the User ran the Tutor on DeepSeek and web search worked with the existing definition, so that part of ADR-0007's gap does not hold.

We rejected a DeepSeek-native shape because it would add a provider branch to the agent specs and store server-tool blocks that do not replay on Anthropic's format, against ADR-0002. We rejected running the Tutor on Claude because it splits one Conversation's requests across two providers, whose thinking blocks do not replay on each other (ADR-0007), and it adds a second paid key for one tool.

## Consequences

- No code or config changes: `model_base_url` and `tutor_model` stay on DeepSeek, and the `web_search` definition is unchanged.
- `tests/contracts/test_live_citations.py` is the live record of this choice. It sends the Tutor's model one `web_search` request and one `search_sources` result made of `search_result` blocks, and checks the citations the UI renders chips from. It is marked `integration` (paid), so it runs only on purpose: `pytest -m integration -k live_citations`.
- The User's check covered web search. Whether DeepSeek returns `search_result_location` citations for `search_sources` results is still open (ADR-0007 says it does not); the second case of that test settles it. If it fails, the Tutor still answers from the passages, but Source citation chips will not appear, and that becomes its own decision.
- The Tutor's tool definitions and stored blocks keep the Anthropic shape, so pointing `model_base_url` back at Anthropic still needs no adapter change.
