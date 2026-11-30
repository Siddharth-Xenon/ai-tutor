"""Browser smoke test: a Visual's frame isolates it, as ADR-0010 depends on.

The real app is served over a socket with a scripted ``ModelClient`` and opened
in headless Chromium. Each case asks the Tutor for one Visual and watches its
frame. Whether a Visual teaches well is out of scope.

Marked ``browser``: a plain ``pytest`` run includes it, and it skips when the
``playwright`` package or its Chromium build is missing (CI installs the
package but no browser). Install the browser once with
``playwright install chromium``; run only these cases with ``pytest -m browser``.
"""

import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app.core.config import Settings
from app.main import create_app
from tests.api.conftest import fake_container
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall

pytest.importorskip("playwright.sync_api", reason="playwright is not installed")
from playwright.sync_api import (
    Browser,
    Error,
    Page,
    Request,
    Route,
    expect,
    sync_playwright,
)

pytestmark = pytest.mark.browser

# The page loads marked and DOMPurify from a CDN; these stand in, so the test
# needs no network and the Tutor's text still renders.
CDN_STUB = (
    "window.marked = { parse: (t) => t }; window.DOMPurify = { sanitize: (h) => h };"
)

# The spec's example: launch speed 20 m/s, g = 9.8 m/s^2, so the range is
# 400 sin(2 angle) / 9.8, which is 35.3 m at 30 degrees and 40.8 m at 45.
PROJECTILE = """
<label>Angle <input type="range" id="angle" min="15" max="75" step="15" value="30">
</label>
<output id="range"></output>
<script>
  const angle = document.getElementById("angle");
  const show = () => {
    const theta = (angle.value * Math.PI) / 180;
    const range = (20 * 20 * Math.sin(2 * theta)) / 9.8;
    document.getElementById("range").textContent = `Range: ${range.toFixed(1)} m`;
  };
  angle.addEventListener("input", show);
  show();
</script>
"""

# Each probe writes "blocked" or "reached" into its own element.
PROBES = """
<p>Own API: <span id="own-api">pending</span></p>
<p>External site: <span id="external">pending</span></p>
<p>Parent page: <span id="parent">pending</span></p>
<script>
  const say = (id, text) => { document.getElementById(id).textContent = text; };
  fetch("/api/v1/conversations").then(
    () => say("own-api", "reached"), () => say("own-api", "blocked"));
  fetch("https://example.com/").then(
    () => say("external", "reached"), () => say("external", "blocked"));
  try {
    const title = parent.document.title;
    say("parent", `reached: ${title}`);
  } catch {
    say("parent", "blocked");
  }
</script>
"""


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


def show_visual(page: Page, model: ScriptedModelClient, html: str) -> None:
    """The User asks; the Tutor calls visualize, the Visualizer submits
    ``html``, and the Tutor replies. Returns once the card is on the page."""
    visualize = {
        "concept": "Projectile motion",
        "idea": "Range peaks at a 45 degree launch angle.",
        "interaction": "Change the launch angle with a slider.",
    }
    submit = {
        "title": "Projectile range",
        "caption": "Drag the angle slider to change the launch angle.",
        "html": html,
    }
    model.script(
        ScriptedReply(
            "Let me show you.", tool_calls=[ToolCall("visualize", visualize)]
        ),
        ScriptedReply("", tool_calls=[ToolCall("submit_visual", submit)]),
        ScriptedReply("Try a few angles."),
    )
    page.goto("/")
    page.locator("#input").fill("Why is 45 degrees the best angle?")
    page.locator("#input").press("Enter")
    expect(page.locator("figure.visual-card")).to_have_count(1)


# --- Cases ------------------------------------------------------------------


def test_a_working_visual_runs_sandboxed_and_responds_to_its_control(
    page: Page, model: ScriptedModelClient
) -> None:
    show_visual(page, model, PROJECTILE)

    frame = page.locator("figure.visual-card iframe.visual-frame")
    assert frame.get_attribute("sandbox") == "allow-scripts"
    visual = page.frame_locator("figure.visual-card iframe.visual-frame")
    expect(visual.locator("#range")).to_have_text("Range: 35.3 m")

    visual.locator("#angle").press("ArrowRight")

    expect(visual.locator("#range")).to_have_text("Range: 40.8 m")


def test_a_visual_cannot_reach_the_network_or_the_page(
    page: Page, model: ScriptedModelClient
) -> None:
    # The external site answers, and allows any origin, if a request gets
    # out: only the frame's own isolation can stop that fetch.
    def answer(route: Route) -> None:
        route.fulfill(body="reached", headers={"Access-Control-Allow-Origin": "*"})

    page.context.route("https://example.com/**", answer)
    # A fetch the CSP blocks never becomes a request. The app's API sends no
    # CORS headers, so its fetch rejects either way: only this log shows that
    # nothing left the frame.
    sent_by_frames: list[str] = []

    def record(request: Request) -> None:
        if request.frame != page.main_frame:
            sent_by_frames.append(request.url)

    page.on("request", record)

    show_visual(page, model, PROBES)

    visual = page.frame_locator("figure.visual-card iframe.visual-frame")
    expect(visual.locator("#own-api")).to_have_text("blocked")
    expect(visual.locator("#external")).to_have_text("blocked")
    expect(visual.locator("#parent")).to_have_text("blocked")
    assert sent_by_frames == []


def test_a_visual_cannot_navigate_its_frame_to_another_page(
    page: Page, model: ScriptedModelClient
) -> None:
    # The sandbox lets a frame navigate itself, and the Visual's own CSP does
    # not govern that; the app page's frame-src does.
    navigated: list[str] = []

    def outside(route: Route) -> None:
        navigated.append(route.request.url)
        route.fulfill(body="<p>An outside page</p>", content_type="text/html")

    page.context.route("https://example.com/**", outside)
    leaves = '<p>Here</p><script>location.href = "https://example.com/";</script>'

    with page.expect_console_message(lambda m: "frame-src" in m.text):
        show_visual(page, model, leaves)

    assert navigated == []


def test_a_visual_that_throws_shows_the_broken_notice(
    page: Page, model: ScriptedModelClient
) -> None:
    # Valid syntax, so it passes the syntax check, but launch() is undefined.
    throws = '<canvas id="path"></canvas><script>launch(45);</script>'

    show_visual(page, model, throws)

    card = page.locator("figure.visual-card")
    expect(card.locator(".visual-broken")).to_have_text(
        "This Visual broke while running. "
        "Ask the Tutor to explain the idea another way."
    )
    expect(card.locator("iframe")).to_have_count(0)


def test_a_reloaded_visual_sits_at_its_call_and_opens_larger_sandboxed(
    page: Page, model: ScriptedModelClient
) -> None:
    show_visual(page, model, PROJECTILE)

    page.reload()
    page.locator("#conversation-list li").first.click()

    # Text, card, text: the card sits where the Tutor called visualize.
    reply = page.locator(".message.assistant")
    parts = reply.locator(":scope > *")
    expect(parts).to_have_count(3)
    expect(parts.nth(0)).to_have_text("Let me show you.")
    expect(parts.nth(1)).to_have_class("visual-card")
    expect(parts.nth(2)).to_have_text("Try a few angles.")
    # The Trace names the Visual as the live stream did.
    visual_lines = page.locator(".trace li", has_text=re.compile(r"^Visual: "))
    expect(visual_lines).to_have_text(["Visual: Projectile range"])

    reply.locator(".visual-open").click()

    dialog = page.locator("dialog.visual-dialog")
    expect(dialog).to_be_visible()
    assert dialog.locator("iframe").get_attribute("sandbox") == "allow-scripts"
    larger = page.frame_locator("dialog.visual-dialog iframe")
    expect(larger.locator("#range")).to_have_text("Range: 35.3 m")
