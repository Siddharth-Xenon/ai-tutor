# Spike 05: open API questions

Run 2026-11-30 against the configured provider: DeepSeek's Anthropic-compatible
endpoint (`https://api.deepseek.com/anthropic`, model `deepseek-v4-pro`), via the
Anthropic SDK with `thinking={"type": "adaptive", "display": "summarized"}`.
Probe script: `scripts/spikes/api_spike_05.py`, run as
`.venv/Scripts/python -m scripts.spikes.api_spike_05 [model]`. It takes the key and
provider from `Settings` (the key from `.env`, never printed) and the model from
`grader_model` unless one is given. It holds every probe below, Q2c included.
None of this was checked against Anthropic's own API: there is no Anthropic key.
In particular, ticket 05 asked for Q2 to be checked on `claude-opus-5-5`, and it
was not: Q2 and Q2c ran on `deepseek-v4-pro` only. Re-run the script with
`model_base_url` pointed at Anthropic and a Claude model before relying on them there.

## Q1. Consecutive user-role messages

**Answer: accepted.** Both shapes returned `200`, `stop_reason=end_turn`, blocks `[thinking, text]`.

| Probe | Roles sent | Result |
|---|---|---|
| Q1a: User message after stored tool results | user, assistant(`tool_use`), user(`tool_result`), user(text) | OK, answered the last message |
| Q1b: User message after a failed turn | user, user | OK, but answered **both** messages |

Consequence: the failure table stands; a new User message is a valid way out of
both states, Retry is not the only one. Caveat from Q1b: the provider merges
consecutive user turns, so the model also answers the failed turn's message. If
that is unwanted, the context builder should drop or label the failed User
message rather than rely on the API to ignore it.

## Q2. `output_config.format` alongside client tools with adaptive thinking

**Answer: no, on DeepSeek.** The field is accepted silently and ignored.

| Probe | Result |
|---|---|
| Q2: `format` (json_schema) + one client tool + adaptive thinking | `stop_reason=tool_use`; no schema-shaped output to check |
| Q2b: `format` alone, no tools | `stop_reason=end_turn`, free prose (Markdown/LaTeX), **not** JSON |

Consequence for the Grader (ticket 11): do not rely on `output_config.format`.
Return the verdict through a forced client tool instead (a `submit_grade` tool
whose `input_schema` is the Grader schema, `tool_choice` forcing it, or the
loop ending when it is called), and validate the input with Pydantic. Whether
DeepSeek honours a forced `tool_choice` with thinking on is for ticket 11 to
confirm. If the provider is switched back to Anthropic, re-run this probe.

### Q2c. Forced `tool_choice` with thinking on (ticket 11, 2026-11-30)

**Answer: yes, on DeepSeek.** One request per row against `deepseek-v4-pro`
with a single `submit_grade` tool and a short grading prompt:

| `tool_choice` | Thinking | Result |
|---|---|---|
| `{"type": "tool", "name": "submit_grade"}` | adaptive, effort `medium` | `200`, `stop_reason=tool_use`, blocks `[thinking, tool_use]`, schema-shaped input |
| `{"type": "any"}` | adaptive, effort `medium` | same |
| `{"type": "auto"}` | adaptive, effort `medium` | same (the model chose the tool unforced) |
| `{"type": "tool", ...}` | off | `[thinking, tool_use]`: DeepSeek still thinks |

Consequence: the Grader forces `submit_grade` (`grader_force_tool=True` in config, the
default) and the loop ends on its first valid call. Anthropic's API rejects a
forced `tool_choice` with thinking on, so set `grader_force_tool` to False in `app/core/config.py` when
pointing at Claude; the prompt still demands the call, and a run that ends
without a valid one is a failed Grader (answer left ungraded).

## Q3. Pinecone hosted rerankers

No Pinecone key exists in `.env`, so this was **not** checked with real calls;
it is from Pinecone's docs, read 2026-11-30.

| Model | Max tokens per query+doc | Plan | Price |
|---|---|---|---|
| `bge-reranker-v2-m3` | 1024 | Starter (free, 500 requests/month included) | $2 / 1k requests |
| `cohere-rerank-4-fast` | 4096 | Standard and up | $2 / 1k rerank units |
| `pinecone-rerank-v0` (deprecated) | 512 | Starter | $2 / 1k requests |

Sources: https://docs.pinecone.io/guides/search/rerank-results ,
https://docs.pinecone.io/models/overview , https://www.pinecone.io/pricing/ .
Max documents per request is on each model's page and was not confirmed here.

Consequence for ticket 23: use `bge-reranker-v2-m3` (free plan). Chunks must
fit in ~1024 tokens together with the query, or they are truncated. An
Experiment 2 run of N queries costs N requests, so the eval fits the free allowance
if under 500 queries per month per configuration set; beyond that, $2 / 1k.
