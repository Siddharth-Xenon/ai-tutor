"""Every way a Subagent run can end leaves its AgentRun with a final status."""

from collections.abc import AsyncGenerator
from typing import cast

import pytest

from app.core.config import Settings
from app.core.ports import ContentBlock
from app.services.agent.events import SubagentEvent
from app.services.agent.loop import AgentLoop
from app.services.agent.spec import AgentSpec
from app.services.agent.subagent import SubagentRunner
from app.services.agent.tool import ToolRegistry
from app.services.agent.usage import RequestMetadata
from tests.fakes.model import ScriptedModelClient, ScriptedReply


class StoreWriteError(Exception):
    pass


class MemoryRunStore:
    """An ``AgentRunStore`` in memory; writes of role ``fail_on`` raise."""

    def __init__(self, fail_on: str | None = None) -> None:
        self.status: dict[str, str | None] = {}
        self._fail_on = fail_on

    async def start(
        self, run_id: str, parent_tool_use_id: str, agent: str, model: str
    ) -> None:
        self.status[run_id] = None

    async def add_message(
        self,
        run_id: str,
        role: str,
        content: list[ContentBlock],
        metadata: RequestMetadata | None,
    ) -> None:
        if role == self._fail_on:
            raise StoreWriteError(role)

    async def finish(self, run_id: str, status: str) -> None:
        if self._fail_on == "finish":
            raise StoreWriteError("finish")
        self.status[run_id] = status


def _runner() -> tuple[SubagentRunner, AgentSpec]:
    settings = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    spec = AgentSpec(
        name="researcher",
        system="Answer.",
        model=settings.grader_model,
        effort="low",
        max_tokens=1000,
        max_tool_rounds=2,
        tools=ToolRegistry([]),
    )
    model = ScriptedModelClient([ScriptedReply("An answer.")])
    return SubagentRunner(AgentLoop(model, settings.prices)), spec


@pytest.mark.parametrize("fail_on", ["user", "assistant"])
async def test_a_failed_store_write_marks_the_run_failed(fail_on: str) -> None:
    runner, spec = _runner()
    store = MemoryRunStore(fail_on=fail_on)

    with pytest.raises(StoreWriteError):
        async for _ in runner.run(spec, "Why?", "toolu_01", store):
            pass

    assert list(store.status.values()) == ["failed"]


async def test_a_run_that_cannot_be_marked_failed_logs_it_and_raises_the_cause(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Broken(MemoryRunStore):
        async def add_message(
            self,
            run_id: str,
            role: str,
            content: list[ContentBlock],
            metadata: RequestMetadata | None,
        ) -> None:
            raise StoreWriteError("add_message")

    runner, spec = _runner()
    store = Broken(fail_on="finish")

    with pytest.raises(StoreWriteError, match="add_message"):
        async for _ in runner.run(spec, "Why?", "toolu_01", store):
            pass

    (record,) = [r for r in caplog.records if r.name == "app.services.agent.subagent"]
    assert "failed" in record.getMessage()
    assert record.exc_info is not None
    assert "finish" in str(record.exc_info[1])


async def test_a_stream_closed_early_marks_the_run_cancelled() -> None:
    runner, spec = _runner()
    store = MemoryRunStore()

    stream = cast(
        AsyncGenerator[SubagentEvent], runner.run(spec, "Why?", "toolu_01", store)
    )
    await anext(stream)  # subagent_start
    await stream.aclose()

    assert list(store.status.values()) == ["cancelled"]
