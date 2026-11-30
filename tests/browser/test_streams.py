"""Browser test: two Conversations streaming at once stay independent.

A Visualizer run takes a minute or more, so the User often opens another
Conversation and asks there meanwhile. When the first reply finishes, the
Conversation on screen (and its own reply, still streaming) must stay as it
is: a finished reply in the background must not redraw it, hide its Stop
button or unlock its Send button.
"""

import threading

import pytest

from tests.fakes.model import ScriptedModelClient, ScriptedReply

pytest.importorskip("playwright.sync_api", reason="playwright is not installed")
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.browser


def send(page: Page, text: str) -> None:
    page.locator("#input").fill(text)
    page.locator("#input").press("Enter")


def test_a_reply_finishing_in_another_conversation_leaves_this_one_streaming(
    page: Page, model: ScriptedModelClient
) -> None:
    first_done = threading.Event()
    second_done = threading.Event()
    model.script(
        ScriptedReply("Working on the first.", release=first_done),
        ScriptedReply("Working on the second.", release=second_done),
    )
    page.goto("/")
    send(page, "First question")
    expect(page.locator(".message.assistant")).to_contain_text("Working on the first.")

    page.locator("#new-conversation").click()
    expect(page.locator(".message")).to_have_count(0)
    send(page, "Second question")
    second = page.locator(".message.assistant")
    expect(second).to_contain_text("Working on the second.")

    with page.expect_request_finished(
        lambda r: r.method == "POST" and "/messages" in r.url
    ):
        first_done.set()
    page.wait_for_timeout(500)  # let the first reply's clean-up run

    # The second Conversation is still on screen and still streaming.
    expect(page.locator(".message.user")).to_have_text(["Second question"])
    expect(second).to_contain_text("Working on the second.")
    expect(page.locator("#stop")).to_be_visible()
    expect(page.locator("#send")).to_be_disabled()

    second_done.set()
    expect(page.locator("#stop")).to_be_hidden()
    expect(page.locator(".message.assistant")).to_have_text(["Working on the second."])
    expect(page.locator("#send")).to_be_enabled()


def test_returning_to_a_conversation_still_streaming_shows_its_live_reply(
    page: Page, model: ScriptedModelClient
) -> None:
    first_done = threading.Event()
    model.script(ScriptedReply("Working on the first.", release=first_done))
    page.goto("/")
    send(page, "First question")
    expect(page.locator(".message.assistant")).to_contain_text("Working on the first.")

    page.locator("#new-conversation").click()
    expect(page.locator(".message")).to_have_count(0)
    expect(page.locator("#stop")).to_be_hidden()
    expect(page.locator("#send")).to_be_enabled()

    page.locator("#conversation-list li", has_text="First question").click()
    expect(page.locator(".message.assistant")).to_contain_text("Working on the first.")
    expect(page.locator("#stop")).to_be_visible()
    expect(page.locator("#send")).to_be_disabled()

    first_done.set()
    expect(page.locator("#stop")).to_be_hidden()
    expect(page.locator(".message.assistant")).to_have_text(["Working on the first."])
