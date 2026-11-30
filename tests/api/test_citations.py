"""Seam 1: the data the UI renders citation chips from.

The live stream carries no citations; after a turn the UI reloads the
Conversation and ``citedText`` in ``app.js`` builds the chips from each stored
assistant ``text`` block's ``citations``. For a web citation it reads ``url``
and ``title``; for a Source citation (``search_result_location``) it reads
``source``, ``title`` and ``cited_text``. These tests pin that those fields
reach the browser unchanged.
"""

from typing import Any

import httpx

from app.core.ports import ContentBlock
from tests.api.conftest import send
from tests.fakes.model import ScriptedModelClient, ScriptedReply

WEB_CITATION: dict[str, Any] = {
    "type": "web_search_result_location",
    "url": "https://python.org/downloads",
    "title": "Python Releases",
    "encrypted_index": "Eo8BCioIAhgBIiQ",
    "cited_text": "Python 3.15.0 is the newest major release.",
}

SOURCE_CITATION: dict[str, Any] = {
    "type": "search_result_location",
    "source": "lecture3.pdf p.1",
    "title": "Closures",
    "cited_text": "A closure captures variables from its enclosing scope.",
    "search_result_index": 0,
    "start_block_index": 0,
    "end_block_index": 0,
}


def cited(text: str, *citations: dict[str, Any]) -> ContentBlock:
    return {"type": "text", "text": text, "citations": list(citations)}


async def new_conversation(client: httpx.AsyncClient) -> str:
    return (await client.post("/api/v1/conversations")).json()["id"]


async def reply_text_blocks(
    client: httpx.AsyncClient, conversation_id: str
) -> list[dict[str, Any]]:
    """The ``text`` blocks of the stored reply, as the UI receives them."""
    body = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    return [
        block
        for message in body["messages"]
        if message["role"] == "assistant"
        for block in message["content"]
        if block["type"] == "text"
    ]


async def test_a_web_citation_reaches_the_ui_with_its_url_and_title(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply(
            "",
            blocks=[
                {"type": "text", "text": "The newest release is "},
                cited("Python 3.15.", WEB_CITATION),
            ],
        )
    )
    conversation = await new_conversation(client)

    await send(client, conversation, "What is the newest Python?")

    plain, with_citation = await reply_text_blocks(client, conversation)
    assert "citations" not in plain
    assert with_citation["text"] == "Python 3.15."
    (citation,) = with_citation["citations"]
    assert citation["url"] == "https://python.org/downloads"
    assert citation["title"] == "Python Releases"


async def test_a_source_citation_reaches_the_ui_with_its_source_and_quote(
    client: httpx.AsyncClient, model: ScriptedModelClient
) -> None:
    model.script(
        ScriptedReply(
            "",
            blocks=[
                cited("Closures keep their scope's variables.", SOURCE_CITATION),
            ],
        )
    )
    conversation = await new_conversation(client)

    await send(client, conversation, "Explain closures from my notes")

    (block,) = await reply_text_blocks(client, conversation)
    (citation,) = block["citations"]
    # No url: the UI tells a Source citation from a web one by its absence.
    assert "url" not in citation
    assert citation["source"] == "lecture3.pdf p.1"
    assert citation["title"] == "Closures"
    assert citation["cited_text"] == (
        "A closure captures variables from its enclosing scope."
    )
