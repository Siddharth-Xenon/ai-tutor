"""The app's lifespan releases what the container opened, even when a step fails."""

import pytest

from app.core.config import Settings
from app.main import create_app
from tests.api.conftest import fake_container
from tests.fakes.tracer import RecordingTracer
from tests.fakes.vectors import FakeVectorStore


async def test_app_shutdown_closes_the_vector_store(settings: Settings) -> None:
    store = FakeVectorStore()
    app = create_app(fake_container(settings, store=store))

    async with app.router.lifespan_context(app):
        assert not store.closed

    assert store.closed


class FailingToClose(FakeVectorStore):
    async def close(self) -> None:
        raise RuntimeError("connection pool wedged")


async def test_a_failed_shutdown_step_still_flushes_the_tracer(
    settings: Settings,
) -> None:
    tracer = RecordingTracer()
    app = create_app(fake_container(settings, store=FailingToClose(), tracer=tracer))

    with pytest.raises(RuntimeError, match="wedged"):
        async with app.router.lifespan_context(app):
            pass

    assert tracer.shut_down


async def test_a_failed_startup_still_releases_what_was_opened(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, tracer = FakeVectorStore(), RecordingTracer()
    container = fake_container(settings, store=store, tracer=tracer)

    async def interrupted_sweep_fails() -> None:
        raise RuntimeError("startup failed")

    monkeypatch.setattr(
        container.ingestion, "fail_interrupted", interrupted_sweep_fails
    )
    app = create_app(container)

    with pytest.raises(RuntimeError, match="startup failed"):
        async with app.router.lifespan_context(app):
            pass

    assert store.closed
    assert tracer.shut_down
