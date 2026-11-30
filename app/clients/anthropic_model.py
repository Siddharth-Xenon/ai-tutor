"""``ModelClient`` over the Anthropic SDK's streaming Messages API."""

from collections.abc import AsyncIterator
from typing import Any

from anthropic import AsyncAnthropic, omit

from app.core.ports import ModelRequest, ModelResponse, ModelStreamEvent, TextDelta

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicModelClient:
    """Sends every request with the options all agents share:

    - adaptive thinking with summarized display (summaries feed the Trace);
    - the explicit effort from the request, never the provider default;
    - prompt caching on the stable system prompt;
    - optionally, Anthropic's server-side refusal fallback.

    Works against any Anthropic-compatible endpoint (ADR-0007). DeepSeek treats
    ``adaptive`` as ``enabled``, ignores ``cache_control`` (it caches on its
    own) and does not support ``fallbacks``, so the fallback is opt-in.
    """

    def __init__(self, client: AsyncAnthropic, *, refusal_fallback: bool) -> None:
        self._client = client
        self._refusal_fallback = refusal_fallback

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
            tools=list(request.tools) if request.tools else omit,  # type: ignore[arg-type]
            tool_choice=request.tool_choice or omit,  # type: ignore[arg-type]
            betas=[FALLBACK_BETA] if self._refusal_fallback else omit,
            fallbacks="default" if self._refusal_fallback else omit,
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
