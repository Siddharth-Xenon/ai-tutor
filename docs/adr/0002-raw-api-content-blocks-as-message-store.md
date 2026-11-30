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
