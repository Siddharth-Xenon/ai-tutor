"""Ticket 05 API spike: throwaway probes against the configured model provider.

Run from the repo root (``-m`` so ``app`` imports):
``.venv/Scripts/python -m scripts.spikes.api_spike_05 [model]``.
The key and the provider come from ``Settings`` (``ANTHROPIC_API_KEY`` in
``.env``, ``model_base_url`` in ``app/core/config.py``); the key is never
printed. The model defaults to ``grader_model``. Prints each probe's request
shape and outcome (HTTP status or stop_reason and content block types).
"""

import sys
from typing import Any

import anthropic

from app.core.config import get_settings

settings = get_settings()
if settings.anthropic_api_key is None:
    raise SystemExit("Set ANTHROPIC_API_KEY in .env first.")
BASE_URL = settings.model_base_url
MODEL = sys.argv[1] if len(sys.argv) > 1 else settings.grader_model
client = anthropic.Anthropic(
    api_key=settings.anthropic_api_key.get_secret_value(), base_url=BASE_URL
)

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
        r = client.messages.create(**{**COMMON, **kwargs})  # kwargs win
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

SUBMIT_GRADE = {
    "name": "submit_grade",
    "description": "Submit the verdict on the learner's answer.",
    "input_schema": SCHEMA,
}
GRADE = [{"role": "user", "content": "Grade: learner says 1/2 + 1/3 = 2/5."}]
FORCED = {"type": "tool", "name": "submit_grade"}
for label, tool_choice, thinking_on in [
    ("forced tool", FORCED, True),
    ("any", {"type": "any"}, True),
    ("auto", {"type": "auto"}, True),
    ("forced tool, thinking off", FORCED, False),
]:
    thinking: dict[str, Any] = {} if thinking_on else {"thinking": {"type": "disabled"}}
    probe(
        f"Q2c tool_choice {label}",
        tools=[SUBMIT_GRADE],
        tool_choice=tool_choice,
        output_config={"effort": "medium"},
        messages=GRADE,
        **thinking,
    )
