"""Seam 1: upload Sources through the real app with a fake ``Extractor``."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.container import Container, build_container
from app.core.exceptions import ExtractionError
from app.main import create_app, prepare
from tests.fakes.extractor import FakeExtractor, fake_document
from tests.fakes.model import ScriptedModelClient
from tests.fakes.vectors import FakeEmbedder, FakeVectorStore

LECTURE = fake_document(
    ["# Closures\n\nA closure captures variables.", "", "## Scope\n\nLexical."]
)


@pytest.fixture
def extractor() -> FakeExtractor:
    return FakeExtractor()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        upload_dir=str(tmp_path / "uploads"),
    )


@pytest.fixture
async def container(
    settings: Settings, extractor: FakeExtractor
) -> AsyncIterator[Container]:
    built = build_container(
        settings,
        model_client=ScriptedModelClient(),
        extractor=extractor,
        embedder=FakeEmbedder(),
        vector_store=FakeVectorStore(),
    )
    await prepare(built)
    yield built
    await built.database.dispose()


@pytest.fixture
async def client(container: Container) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def upload(
    client: httpx.AsyncClient, data: bytes, name: str = "lecture3.pdf"
) -> httpx.Response:
    return await client.post(
        "/api/v1/sources", files={"file": (name, data, "application/pdf")}
    )


async def sources(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    response = await client.get("/api/v1/sources")
    assert response.status_code == 200
    return response.json()


async def test_upload_returns_202_processing_then_becomes_ready(
    client: httpx.AsyncClient,
) -> None:
    response = await upload(client, LECTURE)

    assert response.status_code == 202
    assert response.json()["status"] == "processing"
    assert response.json()["filename"] == "lecture3.pdf"
    (source,) = await sources(client)
    assert source["id"] == response.json()["id"]
    assert source["status"] == "ready"
    assert source["error"] is None
    assert source["page_count"] == 3
    assert source["chunk_count"] == 2


async def test_image_only_pages_are_skipped_and_noted(
    client: httpx.AsyncClient,
) -> None:
    await upload(client, LECTURE)

    (source,) = await sources(client)
    assert source["skipped_pages"] == [2]


async def test_unreadable_file_fails_with_a_reason(
    client: httpx.AsyncClient,
) -> None:
    response = await upload(client, b"garbage", name="broken.pdf")

    assert response.status_code == 202
    (source,) = await sources(client)
    assert source["status"] == "failed"
    assert source["error"] == "Not a readable PDF."


async def test_a_pdf_with_no_text_at_all_fails(client: httpx.AsyncClient) -> None:
    await upload(client, fake_document(["", ""]))

    (source,) = await sources(client)
    assert source["status"] == "failed"
    assert "no text" in source["error"]


async def test_reupload_of_a_ready_source_reuses_it_without_ingesting(
    client: httpx.AsyncClient, extractor: FakeExtractor
) -> None:
    first = (await upload(client, LECTURE)).json()

    second = await upload(client, LECTURE, name="renamed.pdf")

    assert second.status_code == 202
    assert second.json()["id"] == first["id"]
    assert second.json()["status"] == "ready"
    assert extractor.calls == 1
    assert len(await sources(client)) == 1


async def test_reupload_of_a_failed_source_retries_on_the_same_source(
    client: httpx.AsyncClient, extractor: FakeExtractor
) -> None:
    extractor.fail_next = ExtractionError("Disk hiccup.")
    first = (await upload(client, LECTURE)).json()
    assert (await sources(client))[0]["status"] == "failed"

    second = await upload(client, LECTURE)

    assert second.json()["id"] == first["id"]
    assert second.json()["status"] == "processing"
    (source,) = await sources(client)
    assert source["status"] == "ready"
    assert source["error"] is None
    assert source["chunk_count"] == 2


async def test_non_pdf_upload_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/sources", files={"file": ("notes.txt", b"hi", "text/plain")}
    )

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "not_a_pdf"
    assert await sources(client) == []


async def test_sources_left_processing_are_failed_interrupted_on_startup(
    settings: Settings, container: Container
) -> None:
    # Registered but never ingested: the process "died" mid-ingestion.
    await container.ingestion.upload("lecture3.pdf", LECTURE)
    await container.database.dispose()

    restarted = build_container(
        settings, model_client=ScriptedModelClient(), extractor=FakeExtractor()
    )
    await prepare(restarted)
    transport = httpx.ASGITransport(app=create_app(restarted))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        (source,) = await sources(c)
    await restarted.database.dispose()

    assert source["status"] == "failed"
    assert source["error"] == "interrupted"
