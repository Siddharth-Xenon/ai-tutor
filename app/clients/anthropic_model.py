"""``ModelClient`` over the Anthropic SDK's streaming Messages API."""

from collections.abc import AsyncIterator
from typing import Any

from anthropic import AsyncAnthropic

from app.core.ports import ModelRequest, ModelResponse, ModelStreamEvent, TextDelta

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicModelClient:
    """Sends every request with the options all agents share:

    - adaptive thinking with summarized display (summaries feed the Trace);
    - the explicit effort from the request (Opus 5.5 defaults to ``medium``);
    - the server-side refusal fallback, routed by refusal category;
    - prompt caching on the stable system prompt.
    """

    def __init__(self, client: AsyncAnthropic) -> None:
        self._client = client

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        async with self._client.beta.messages.stream(
            model=request.model,
            max_tokens=request.max_tokens,
            system=[
                {
                    "type": "text",
                    "text": request.system,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=list(request.messages),  # type: ignore[arg-type]
            thinking={"type": "adaptive", "display": "summarized"},
            output_config={"effort": request.effort},  # type: ignore[typeddict-item]
            betas=[FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            async for event in stream:
                if event.type == "content_block_delta" and event.delta.type == (
                    "text_delta"
                ):
                    yield TextDelta(event.delta.text)
            final = await stream.get_final_message()

        yield ModelResponse(
            model=final.model,
            # Exact blocks (ADR-0002); None fields are dropped so the blocks
            # can be replayed as request params unchanged.
            content=[
                block.model_dump(mode="json", exclude_none=True)
                for block in final.content
            ],
            stop_reason=final.stop_reason,
            usage=_usage(final.usage.model_dump(mode="json")),
        )


def _usage(raw: dict[str, Any]) -> dict[str, int]:
    keys = (
        "input_tokens",
        "output_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
    )
    return {key: int(raw.get(key) or 0) for key in keys}
