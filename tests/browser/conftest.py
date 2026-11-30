"""Browser fixtures: the real app on a socket with a scripted ``ModelClient``,
opened in headless Chromium. Every case skips when Playwright or its Chromium
build is missing (install the browser with ``playwright install chromium``)."""

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app.core.config import Settings
from app.main import create_app
from tests.api.conftest import fake_container
from tests.fakes.model import ScriptedModelClient

pytest.importorskip("playwright.sync_api", reason="playwright is not installed")
from playwright.sync_api import Browser, Error, Page, Route, sync_playwright

# The page loads marked and DOMPurify from a CDN; these stand in, so the test
# needs no network and the Tutor's text still renders.
CDN_STUB = (
    "window.marked = { parse: (t) => t }; window.DOMPurify = { sanitize: (h) => h };"
)


# --- Serving the app --------------------------------------------------------


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    """Headless Chromium, or a skip when Playwright's build isn't installed."""
    with sync_playwright() as playwright:
        try:
            launched = playwright.chromium.launch()
        except Error as error:
            first_line = error.message.splitlines()[0]
            pytest.skip(f"no Chromium (playwright install chromium): {first_line}")
        yield launched
        launched.close()


@pytest.fixture
def model() -> ScriptedModelClient:
    """Each case's own: a reply one case leaves unused can't reach the next."""
    return ScriptedModelClient()


@pytest.fixture
def app_url(tmp_path: Path, model: ScriptedModelClient) -> Iterator[str]:
    """The real app on a free local port, served from a thread by uvicorn,
    with its own database for each case.

    All database work runs on uvicorn's loop, the only one that touches the
    async engine and the scripted model."""
    data = tmp_path
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=f"sqlite+aiosqlite:///{data / 'test.db'}",
        upload_dir=str(data / "uploads"),
    )
    app = create_app(fake_container(settings, model=model))
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive(), "uvicorn stopped before it started"
        assert time.monotonic() < deadline, "uvicorn did not start in 10 s"
        time.sleep(0.05)
    port: int = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def page(browser: Browser, app_url: str) -> Iterator[Page]:
    context = browser.new_context(base_url=app_url)

    def stub_cdn(route: Route) -> None:
        route.fulfill(content_type="application/javascript", body=CDN_STUB)

    context.route("https://cdn.jsdelivr.net/**", stub_cdn)
    opened = context.new_page()
    yield opened
    context.close()
