"""Seam 1 fixtures: the real app through the container, a fake at every port."""

import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core import container as container_module
from app.core.config import Settings
from app.core.container import Container, build_container
from app.core.ports import Embedder, Extractor, ModelClient, Tracer, VectorStore
from app.main import create_app, prepare
from app.services.agent.tool import Tool
from tests.fakes.extractor import FakeExtractor
from tests.fakes.model import ScriptedModelClient
from tests.fakes.tracer import RecordingTracer
from tests.fakes.vectors import FakeEmbedder, FakeVectorStore

REAL_ADAPTER_BUILDERS = (
    "build_model_client",
    "build_tracer",
    "build_extractor",
    "build_embedder",
    "build_vector_store",
)


@pytest.fixture(autouse=True)
def no_real_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fails any API test whose container builds a real adapter. Keys in the
    shell would otherwise turn a missed port into a paid call or real spans."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(
            "An API test built a real adapter: give build_container a fake "
            "for every port (see fake_container)."
        )

    for name in REAL_ADAPTER_BUILDERS:
        monkeypatch.setattr(container_module, name, refuse)


def fake_container(
    settings: Settings,
    *,
    model: ModelClient | None = None,
    extractor: Extractor | None = None,
    embedder: Embedder | None = None,
    store: VectorStore | None = None,
    tracer: Tracer | None = None,
    extra_tools: Sequence[Tool] = (),
) -> Container:
    """``build_container`` with a fake at every port; pass one to keep a handle
    on it. For containers a test builds itself (a restart, a lifespan)."""
    return build_container(
        settings,
        model_client=model or ScriptedModelClient(),
        extractor=extractor or FakeExtractor(),
        embedder=embedder or FakeEmbedder(),
        vector_store=store or FakeVectorStore(),
        tracer=tracer or RecordingTracer(),
        extra_tools=extra_tools,
    )


@pytest.fixture
def model() -> ScriptedModelClient:
    return ScriptedModelClient()


@pytest.fixture
def tracer() -> RecordingTracer:
    return RecordingTracer()


@pytest.fixture
def extractor() -> FakeExtractor:
    return FakeExtractor()


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def store() -> FakeVectorStore:
    return FakeVectorStore()


@pytest.fixture
def extra_tools() -> Sequence[Tool]:
    """Tools a test adds beside the Tutor's own, to probe the loop."""
    return ()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        upload_dir=str(tmp_path / "uploads"),
        # Fake stores are visible at once or never; don't wait a minute.
        visibility_timeout_s=0.5,
    )


@pytest.fixture
async def container(
    settings: Settings,
    model: ScriptedModelClient,
    extractor: FakeExtractor,
    embedder: FakeEmbedder,
    store: FakeVectorStore,
    tracer: RecordingTracer,
    extra_tools: Sequence[Tool],
) -> AsyncIterator[Container]:
    """The app's container with a fake at every port. Override a port's
    fixture in a test file to change that fake."""
    built = fake_container(
        settings,
        model=model,
        extractor=extractor,
        embedder=embedder,
        store=store,
        tracer=tracer,
        extra_tools=extra_tools,
    )
    await prepare(built)
    yield built
    await built.database.dispose()


@pytest.fixture
async def client(container: Container) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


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
