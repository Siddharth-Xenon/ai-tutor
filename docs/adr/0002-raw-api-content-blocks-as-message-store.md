---
status: accepted
---

# Store raw Messages API content blocks as the only message record

Each Conversation message is stored as the exact Messages API content blocks the model produced or received, as JSON (text, thinking, `tool_use`, `tool_result`, `search_result`, `server_tool_use`, and so on), not as a cleaned-up messages table. The UI's Trace is derived from these same rows. Opus 5.5 keeps its reasoning only when history is replayed unchanged and append-only, so a normalized table would have to be turned back into exact blocks on every turn. Keeping one store also means the Trace cannot drift from what the model actually saw.

## Consequences

- The storage schema follows the API's block shapes, so a new block type (a new server tool, for example) needs only Trace rendering, not a migration.
- Anything that wants a flat transcript (search, export) has to derive it from the blocks.
- Per-request facts the API returns outside the content (model, `usage`, timings, stop reason) are stored beside the blocks as metadata, never inside them, so the blocks stay exact.
- A stored Conversation is a complete recording: demo mode replays it with no model call and needs no separate recording format.
- "Exact" means the blocks as the SDK parsed them, with null fields dropped (`model_dump(exclude_none=True)` in `clients/anthropic_model.py`). The SDK's block models carry optional fields the response left out as `None`; dropping them means a stored block can be sent back as a request param unchanged. Nothing the API sent with a value is dropped.
- The context message (the Tutor's view of the User's Concepts, Mastery and Sources, added when it changes) is a stored row with role `system`, so the Trace can tell it apart, but the Messages API has no mid-conversation system role. `to_api_history` (`services/tutor/context.py`) therefore folds it into the user turn before it as a text block when it builds the request; if there is no user turn before it, it is sent as a user turn of its own. The stored rows are never rewritten, so history stays append-only.
- Facts about a reply that no message records, such as Stop, a disconnect or the tool-round cap, are stored in `reply_notices`, beside the messages and never sent to the model.
