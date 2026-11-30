"""A recording for demo playback: stored transcripts read back as model responses
and tool results (ADR-0002: the stored Conversation is the recording).

A transcript is a list of ``{role, content, request?}`` messages, the shape an
AgentRun stores and a Conversation's messages take once read. Each run starts
from its first user message, so the responses that followed it are listed
under that message's first text: playback of any run (Tutor, Researcher,
Grader) gets its own responses in order, even when runs interleave.
"""

import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.core.ports import ApiMessage, ContentBlock, ModelRequest, ModelResponse

type Transcript = Sequence[dict[str, Any]]


class RecordingExhaustedError(Exception):
    """Playback asked for a response the recording does not hold."""


def run_key(messages: Sequence[ApiMessage]) -> str:
    """The first text block of the first message: what a run starts from."""
    if not messages:
        return ""
    for block in messages[0]["content"]:
        if block.get("type") == "text":
            return str(block.get("text", ""))
    return ""


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


@dataclass(slots=True)
class Recording:
    """Recorded responses by run key, and tool results by ``(name, input)``."""

    responses: dict[str, list[ModelResponse]] = field(
        default_factory=lambda: defaultdict[str, list[ModelResponse]](list)
    )
    tool_results: dict[tuple[str, str], list[ContentBlock]] = field(
        default_factory=dict[tuple[str, str], list[ContentBlock]]
    )
    is_error: set[tuple[str, str]] = field(default_factory=set[tuple[str, str]])

    @classmethod
    def of(cls, transcripts: Iterable[Transcript]) -> Recording:
        recording = cls()
        for transcript in transcripts:
            recording.add(transcript)
        return recording

    def add(self, transcript: Transcript) -> None:
        key = run_key(
            [{"role": m["role"], "content": m["content"]} for m in transcript]
        )
        calls: dict[str, tuple[str, Any]] = {}
        for message in transcript:
            content: list[ContentBlock] = message["content"]
            request = message.get("request")
            if message["role"] == "assistant" and request:
                self.responses[key].append(
                    ModelResponse(
                        model=request["model"],
                        content=list(content),
                        stop_reason=request.get("stop_reason"),
                        usage=dict(request.get("usage") or {}),
                    )
                )
            for block in content:
                if block.get("type") == "tool_use":
                    calls[block["id"]] = (block["name"], block.get("input") or {})
                elif block.get("type") == "tool_result":
                    call = calls.get(block.get("tool_use_id", ""))
                    if call is None:
                        continue
                    result_key = (call[0], canonical(call[1]))
                    self.tool_results[result_key] = list(block.get("content") or [])
                    if block.get("is_error"):
                        self.is_error.add(result_key)

    def next_response(self, request: ModelRequest) -> ModelResponse:
        # Stateless: the next response is the one after as many as the run
        # has already had, so playback can start over any number of times.
        recorded = self.responses.get(run_key(request.messages), [])
        index = sum(1 for m in request.messages if m["role"] == "assistant")
        if index >= len(recorded):
            raise RecordingExhaustedError(
                "The recording holds no further response for this run."
            )
        return recorded[index]

    def tool_result(self, name: str, tool_input: Any) -> list[ContentBlock] | None:
        return self.tool_results.get((name, canonical(tool_input)))
