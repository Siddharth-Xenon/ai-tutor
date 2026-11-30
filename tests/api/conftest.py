"""Seam 1 fixtures: the real app through the container, fakes at the ports."""

import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.container import build_container
from app.main import create_app
from app.services.agent.tool import Tool
from tests.fakes.model import ScriptedModelClient
from tests.fakes.tracer import RecordingTracer


@pytest.fixture
def model() -> ScriptedModelClient:
    return ScriptedModelClient()


@pytest.fixture
def tracer() -> RecordingTracer:
    """Records spans; also keeps tests off a real Langfuse project even when
    its keys are set in the shell."""
    return RecordingTracer()


@pytest.fixture
def extra_tools() -> Sequence[Tool]:
    """Tools a test adds beside the Tutor's own, to probe the loop."""
    return ()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
    )


@pytest.fixture
async def client(
    settings: Settings,
    model: ScriptedModelClient,
    extra_tools: Sequence[Tool],
    tracer: RecordingTracer,
) -> AsyncIterator[httpx.AsyncClient]:
    container = build_container(
        settings, model_client=model, tracer=tracer, extra_tools=extra_tools
    )
    app = create_app(container)
    await container.database.create_all()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await container.database.dispose()


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for frame in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in frame.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


async def send(client: httpx.AsyncClient, conversation_id: str, text: str) -> str:
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages", json={"text": text}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return response.text
