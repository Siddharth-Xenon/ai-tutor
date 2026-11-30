"""A recording for demo playback: stored transcripts read back as model responses
and tool results (ADR-0002: the stored Conversation is the recording).

A transcript is a list of ``{role, content, request?}`` messages, the shape an
AgentRun stores and a Conversation's messages take once read. Each response is
keyed by its run's identity at that point: how many replies came before it and
everything the run had been told by then (the first text of each user-role
message: the brief or the User's messages). Playback of any run (Tutor,
Researcher, Grader) then gets its own responses, even when runs interleave or
open the same way. Where two recorded runs had been told the same, the one
whose replies the request already carries wins, so a replay stays on one run.
"""

import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.core.ports import ApiMessage, ContentBlock, ModelRequest, ModelResponse

type Transcript = Sequence[dict[str, Any]]

type RunKey = tuple[int, tuple[str, ...]]
"""How many replies a run has had, and what it had been told by then."""


class RecordingExhaustedError(Exception):
    """Playback asked for a response the recording does not hold."""


def run_key(messages: Sequence[ApiMessage]) -> RunKey:
    """The reply count and the first text block of each user-role message.

    That block is what the caller or the User sent. A context message folded in
    after it is rebuilt during playback, and tool results can be recomputed
    (a Quiz result's Mastery), so neither is part of a run's identity.
    """
    replies = 0
    told: list[str] = []
    for message in messages:
        if message["role"] == "assistant":
            replies += 1
            continue
        for block in message["content"]:
            if block.get("type") == "text":
                told.append(str(block.get("text", "")))
                break
    return replies, tuple(told)


def prior_replies_key(messages: Sequence[ApiMessage]) -> str:
    """The run's replies so far as one canonical string, to match a
    recorded reply against: playback sends them unchanged."""
    return canonical([m["content"] for m in messages if m["role"] == "assistant"])


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class _Reply:
    prior_replies: str
    """The replies before this one in its run (``prior_replies_key``)."""
    response: ModelResponse


@dataclass(slots=True)
class Recording:
    """Recorded responses by run key, and tool results by ``(name, input)``."""

    responses: dict[RunKey, list[_Reply]] = field(
        default_factory=lambda: defaultdict[RunKey, list[_Reply]](list)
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
        messages: list[ApiMessage] = [
            {"role": m["role"], "content": m["content"]} for m in transcript
        ]
        calls: dict[str, tuple[str, Any]] = {}
        for position, message in enumerate(transcript):
            content: list[ContentBlock] = message["content"]
            request = message.get("request")
            if message["role"] == "assistant" and request:
                before = messages[:position]
                response = ModelResponse(
                    model=request["model"],
                    content=list(content),
                    stop_reason=request.get("stop_reason"),
                    usage=dict(request.get("usage") or {}),
                )
                self.responses[run_key(before)].append(
                    _Reply(prior_replies_key(before), response)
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
        # Stateless: the key comes from the request alone, so playback can
        # start over any number of times.
        recorded = self.responses.get(run_key(request.messages), [])
        if not recorded:
            raise RecordingExhaustedError(
                "The recording holds no further response for this run."
            )
        prior = prior_replies_key(request.messages)
        same_run = (r.response for r in recorded if r.prior_replies == prior)
        return next(same_run, recorded[0].response)

    def tool_result(self, name: str, tool_input: Any) -> list[ContentBlock] | None:
        return self.tool_results.get((name, canonical(tool_input)))
