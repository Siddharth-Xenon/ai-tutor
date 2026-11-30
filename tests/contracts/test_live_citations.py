"""Live check of web search and citations on the configured provider (ADR-0007).

Integration only: these call the real ``ModelClient`` with the Tutor's model
and cost a few cents, so a plain ``pytest`` leaves them out. Run them with::

    pytest -m integration -k live_citations

They send the Tutor's request shapes as the app builds them: the
``web_search`` server tool from ``tutor_spec``, and ``search_result`` blocks in
a ``search_sources`` tool result.
"""

from typing import Any, cast

from app.core.config import Settings
from app.core.container import build_model_client
from app.core.ports import ApiMessage, ContentBlock, ModelRequest, ModelResponse
from app.services.tutor.specs import WEB_SEARCH
from app.services.tutor.tools.search_sources import SearchSources, SearchSourcesInput
from tests.contracts.conftest import live

pytestmark = live(Settings().anthropic_api_key, "ANTHROPIC_API_KEY")

SEARCH_SOURCES_TOOL: dict[str, Any] = {
    "name": SearchSources.name,
    "description": SearchSources.description,
    "input_schema": SearchSourcesInput.model_json_schema(),
}

LECTURE_PASSAGE: ContentBlock = {
    "type": "search_result",
    "source": "lecture3.pdf p.1",
    "title": "Closures",
    "content": [
        {
            "type": "text",
            "text": "A closure captures variables from its enclosing scope, "
            "so an inner function can still read them after the outer one returns.",
        }
    ],
    "citations": {"enabled": True},
}

MAX_PAUSES = 3
"""``pause_turn`` resends, as the agent loop does, before the check gives up."""


async def complete(
    messages: list[ApiMessage], tools: list[dict[str, Any]]
) -> ModelResponse:
    """One reply from the real client, resending on ``pause_turn``."""
    settings = Settings()
    client = build_model_client(settings)
    for _ in range(MAX_PAUSES + 1):
        request = ModelRequest(
            model=settings.tutor_model,
            effort=settings.tutor_effort,
            system="You are a concise tutor. Cite what you use.",
            messages=messages,
            max_tokens=4000,
            tools=tools,
        )
        final = [e async for e in client.stream(request)][-1]
        assert isinstance(final, ModelResponse)
        if final.stop_reason != "pause_turn":
            return final
        messages = [*messages, {"role": "assistant", "content": final.content}]
    raise AssertionError(f"Still paused after {MAX_PAUSES} resends")


def citations(response: ModelResponse) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for block in response.content:
        if block["type"] == "text":
            found.extend(block.get("citations") or [])
    return found


async def test_web_search_runs_and_the_answer_cites_its_pages() -> None:
    response = await complete(
        [
            {
                "role": "user",
                "content": "Search the web: what is the latest stable Python "
                "release? Answer in one sentence and cite the page.",
            }
        ],
        tools=[WEB_SEARCH],
    )

    calls = [b for b in response.content if b["type"] == "server_tool_use"]
    assert [c["name"] for c in calls][:1] == ["web_search"], response.content
    (result, *_) = [
        b for b in response.content if b["type"] == "web_search_tool_result"
    ]
    # An error result is an object, not a list of hits.
    assert isinstance(result["content"], list), result["content"]
    hits = cast(list[dict[str, Any]], result["content"])
    assert hits
    assert all(hit["url"].startswith("http") for hit in hits)
    # The UI's web chips need a url and a title on each web citation.
    web = [c for c in citations(response) if c["type"] == "web_search_result_location"]
    assert web, response.content
    assert all(c["url"].startswith("http") and c.get("title") for c in web)


async def test_an_answer_from_search_results_cites_the_source() -> None:
    question: ApiMessage = {
        "role": "user",
        "content": "What does my lecture say a closure captures? Look it up "
        "in my notes with search_sources before answering.",
    }
    first = await complete([question], tools=[SEARCH_SOURCES_TOOL])
    calls = [b for b in first.content if b["type"] == "tool_use"]
    assert calls, f"The model did not call search_sources: {first.content}"

    answer = await complete(
        [
            question,
            {"role": "assistant", "content": first.content},
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": call["id"],
                        "content": [LECTURE_PASSAGE],
                    }
                    for call in calls
                ],
            },
        ],
        tools=[SEARCH_SOURCES_TOOL],
    )

    # The UI's Source chips need source, title and cited_text, and no url.
    found = [c for c in citations(answer) if c["type"] == "search_result_location"]
    assert found, answer.content
    assert {c["source"] for c in found} == {"lecture3.pdf p.1"}
    assert all(c["title"] == "Closures" and c["cited_text"] for c in found)
