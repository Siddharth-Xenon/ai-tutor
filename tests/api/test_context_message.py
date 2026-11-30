"""Seam 1: the context message, through the real app."""

from typing import Any

import httpx
import pytest

from app.core.config import Settings
from tests.api.conftest import send
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall


async def new_conversation(client: httpx.AsyncClient) -> str:
    return (await client.post("/api/v1/conversations")).json()["id"]


async def stored(client: httpx.AsyncClient, conversation_id: str) -> list[Any]:
    body = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    return body["messages"]


def explain(*concepts: str) -> ScriptedReply:
    return ScriptedReply(
        "", tool_calls=[ToolCall("mark_explained", {"concept": c}) for c in concepts]
    )


def context_texts(messages: list[Any]) -> list[str]:
    return [m["content"][0]["text"] for m in messages if m["role"] == "system"]


async def test_no_context_message_while_the_user_has_no_concepts(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(ScriptedReply("Hi."))
    conversation = await new_conversation(client)

    await send(client, conversation, "Hello")

    assert context_texts(await stored(client, conversation)) == []


async def test_context_message_follows_the_users_message_and_lists_mastery(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        explain("Gradient Descent"), ScriptedReply("Ok."), ScriptedReply("Hi.")
    )
    conversation = await new_conversation(client)
    await send(client, conversation, "Teach me")

    await send(client, conversation, "Again")

    messages = await stored(client, conversation)
    roles = [m["role"] for m in messages]
    assert roles[-3:] == ["user", "system", "assistant"]
    (text,) = context_texts(messages)
    assert "Gradient Descent: introduced" in text
    # The model sees it after the User's text, in the same user turn.
    sent = model.requests[-1].messages[-1]
    assert sent["role"] == "user"
    assert [b["text"] for b in sent["content"]] == ["Again", text]


async def test_context_message_is_resent_only_when_the_snapshot_changes(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        explain("A"),
        ScriptedReply("Ok."),
        ScriptedReply("Same."),
        ScriptedReply("Same again."),
        explain("B"),
        ScriptedReply("Ok."),
        ScriptedReply("Changed."),
    )
    conversation = await new_conversation(client)
    for text in ["one", "two", "three", "four", "five"]:
        await send(client, conversation, text)

    messages = await stored(client, conversation)
    texts = context_texts(messages)
    assert len(texts) == 2
    assert "A: introduced" in texts[0]
    assert "B" not in texts[0]
    assert "B: introduced" in texts[1]
    # Earlier context messages are replayed unchanged to the model.
    replayed = [
        b["text"]
        for m in model.requests[-1].messages
        if m["role"] == "user"
        for b in m["content"]
        if b.get("type") == "text"
    ]
    assert texts[0] in replayed
    assert texts[1] in replayed


class TestCap:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"context_max_concepts": 2})

    async def test_context_message_holds_only_the_most_recently_touched_concepts(
        self, client: httpx.AsyncClient, model: ScriptedModelClient
    ) -> None:
        model.script(
            explain("First"),
            explain("Second"),
            explain("Third"),
            ScriptedReply("Ok."),
            ScriptedReply("Hi."),
        )
        conversation = await new_conversation(client)
        await send(client, conversation, "Teach")

        await send(client, conversation, "Next")

        (text,) = context_texts(await stored(client, conversation))
        assert "Third" in text
        assert "Second" in text
        assert "First" not in text


def test_context_cap_defaults_to_50() -> None:
    assert Settings(_env_file=None).context_max_concepts == 50  # pyright: ignore[reportCallIssue]


def test_tutor_prompt_tells_it_to_reuse_concept_names() -> None:
    from app.services.tutor.specs import load_prompt

    assert "context message" in load_prompt("tutor").lower()
