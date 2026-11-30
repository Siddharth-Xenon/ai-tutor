"""Ticket 05 API spike: throwaway probes against the configured model provider.

Run from the repo root:
``.venv/Scripts/python scripts/spikes/api_spike_05.py [env_file]``.
Reads the key from the env file and never prints it. Prints each probe's
request shape and outcome (HTTP status or stop_reason and content block types).
"""

import sys
from pathlib import Path
from typing import Any

import anthropic

ENV = Path(sys.argv[1] if len(sys.argv) > 1 else ".env")
env: dict[str, str] = {}
for line in ENV.read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip()

BASE_URL = env.get("MODEL_BASE_URL") or "https://api.deepseek.com/anthropic"
MODEL = env.get("TUTOR_MODEL") or "deepseek-v4-pro"
client = anthropic.Anthropic(api_key=env["ANTHROPIC_API_KEY"], base_url=BASE_URL)

TOOL = {
    "name": "get_mastery",
    "description": "Return the learner's mastery for a topic.",
    "input_schema": {
        "type": "object",
        "properties": {"topic": {"type": "string"}},
        "required": ["topic"],
    },
}
COMMON: dict[str, Any] = {
    "model": MODEL,
    "max_tokens": 2000,
    "thinking": {"type": "adaptive", "display": "summarized"},
}
SCHEMA = {
    "type": "object",
    "properties": {"correct": {"type": "boolean"}, "feedback": {"type": "string"}},
    "required": ["correct", "feedback"],
    "additionalProperties": False,
}


def probe(name: str, **kwargs: Any) -> None:
    """Send one request and print its shape and outcome."""
    print(f"\n=== {name} ===")
    print("roles:", [m["role"] for m in kwargs["messages"]])
    try:
        r = client.messages.create(**COMMON, **kwargs)
        print(
            "OK stop_reason:", r.stop_reason, "| blocks:", [b.type for b in r.content]
        )
        for b in r.content:
            if b.type == "text":
                print("text:", b.text[:300])
    except anthropic.APIStatusError as e:
        print("HTTP", e.status_code, str(e.message)[:400])


print("provider:", BASE_URL, "model:", MODEL)

probe(
    "Q1a user message after stored tool_result",
    tools=[TOOL],
    messages=[
        {"role": "user", "content": "What is my mastery of fractions?"},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_01",
                    "name": "get_mastery",
                    "input": {"topic": "fractions"},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "toolu_01", "content": "0.4"}
            ],
        },
        {"role": "user", "content": "Ignore that. Say hello in one word."},
    ],
)
probe(
    "Q1b user message after a failed turn (no assistant reply)",
    messages=[
        {"role": "user", "content": "Explain fractions."},
        {"role": "user", "content": "Say hello in one word."},
    ],
)
probe(
    "Q2 output_config.format + client tools + adaptive thinking",
    tools=[TOOL],
    output_config={
        "effort": "medium",
        "format": {"type": "json_schema", "schema": SCHEMA},
    },
    messages=[{"role": "user", "content": "Grade: learner says 1/2 + 1/3 = 2/5."}],
)
probe(
    "Q2b output_config.format without tools",
    output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
    messages=[{"role": "user", "content": "Grade: learner says 1/2 + 1/3 = 2/5."}],
)
