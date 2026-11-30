"""Seam 2: every ``ModelClient`` streams to the same final blocks, stop reason
and usage. Runs against the fake and replay clients; the Anthropic adapter case
is an integration test (``pytest -m integration``, a few cents)."""

from collections.abc import Callable

import pytest

from app.core.config import Settings
from app.core.container import build_model_client, build_replay_model_client
from app.core.ports import ModelClient, ModelRequest, ModelResponse, TextDelta
from app.services.agent.recording import Recording
from tests.contracts.conftest import live
from tests.fakes.model import ScriptedModelClient, ScriptedReply

USAGE_KEYS = {
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
}


def _fake() -> ModelClient:
    return ScriptedModelClient([ScriptedReply("Paris is the capital of France.")])


def _replay() -> ModelClient:
    """Fed from a stored transcript, shaped exactly as a Conversation stores it."""
    transcript = [
        {"role": "user", "content": [{"type": "text", "text": "Capital of France?"}]},
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "Easy.", "signature": "s"},
                {"type": "text", "text": "Paris is the capital of France."},
            ],
            "request": {
                "model": "deepseek-v4-pro",
                "usage": dict.fromkeys(USAGE_KEYS, 0) | {"output_tokens": 9},
                "stop_reason": "end_turn",
                "time_to_first_token_ms": 300,
                "total_ms": 900,
                "cost_usd": 0.0001,
            },
        },
    ]
    return build_replay_model_client(Recording.of([transcript]), delay_s=0)


def _anthropic() -> ModelClient:
    return build_model_client(Settings())


CLIENTS = [
    pytest.param(_fake, id="fake"),
    pytest.param(_replay, id="replay"),
    pytest.param(
        _anthropic,
        id="anthropic",
        marks=live(Settings().anthropic_api_key, "ANTHROPIC_API_KEY"),
    ),
]


@pytest.mark.parametrize("make_client", CLIENTS)
async def test_stream_ends_with_one_response_matching_the_deltas(
    make_client: Callable[[], ModelClient],
) -> None:
    client = make_client()
    request = ModelRequest(
        model=Settings().tutor_model,
        effort="low",
        system="Answer in one short sentence.",
        messages=[
            {
                "role": "user",
                "content": [{"type": "text", "text": "Capital of France?"}],
            }
        ],
        max_tokens=2000,
    )

    events = [event async for event in client.stream(request)]

    *deltas, final = events
    assert all(isinstance(d, TextDelta) for d in deltas)
    assert isinstance(final, ModelResponse)
    streamed = "".join(d.text for d in deltas if isinstance(d, TextDelta))
    stored = "".join(b["text"] for b in final.content if b["type"] == "text")
    assert streamed == stored
    assert "Paris" in stored
    assert final.stop_reason == "end_turn"
    assert set(final.usage) >= USAGE_KEYS
    assert all(isinstance(final.usage[k], int) for k in USAGE_KEYS)
    assert final.usage["output_tokens"] > 0
    assert final.model
