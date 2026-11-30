"""``create_app()``: exception handlers, the API router and the static UI."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.container import Container, build_container
from app.core.exception_handlers import register_exception_handlers

STATIC_DIR = Path(__file__).resolve().parent / "static"

FRAME_POLICY = "frame-src 'none'"
"""The app page may load no frame by URL. A Visual's ``srcdoc`` frame fetches
nothing, so it still loads; a Visual that navigates its own frame elsewhere
is refused (ADR-0010)."""


class FramePolicyMiddleware:
    """Adds ``FRAME_POLICY`` as a Content-Security-Policy to every response.

    The sandbox lets a frame navigate itself, and the Visual's own CSP does not
    govern that navigation: only the embedding page's ``frame-src`` does. Pure
    ASGI, so streamed replies pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def send_with_policy(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).append(
                    "Content-Security-Policy", FRAME_POLICY
                )
            await send(message)

        await self._app(scope, receive, send_with_policy)


async def prepare(container: Container) -> None:
    """Startup work: create missing tables, then fail Sources a restart cut off."""
    await container.database.create_all()
    await container.ingestion.fail_interrupted()


def create_app(container: Container | None = None) -> FastAPI:
    """Build the app around a container; production builds its own."""
    resolved = container or build_container(get_settings())

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        # Callbacks run in reverse order on exit, each even when startup or an
        # earlier one raised: a failed dispose must not leave spans unflushed.
        async with AsyncExitStack() as cleanup:
            # Flushes buffered spans; blocking network I/O, so off the loop.
            cleanup.push_async_callback(asyncio.to_thread, resolved.tracer.shutdown)
            cleanup.push_async_callback(resolved.vector_store.close)
            cleanup.push_async_callback(resolved.database.dispose)
            await prepare(resolved)
            yield

    app = FastAPI(title="AI Tutor", version="0.1.0", lifespan=lifespan)
    app.state.container = resolved
    register_exception_handlers(app)
    app.add_middleware(FramePolicyMiddleware)
    app.include_router(api_router)
    # Mounted last so /api routes win; html=True serves index.html at "/".
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


DEMO_DATABASE = Path("data/demo.db")


def create_demo_app() -> FastAPI:
    """Demo mode on the copy of the fixture database ``python -m app demo``
    made; no key is needed, and an exported one is never used."""
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{DEMO_DATABASE.as_posix()}",
        upload_dir="data/demo-uploads",
    )
    return create_app(build_container(settings, demo_mode=True))
