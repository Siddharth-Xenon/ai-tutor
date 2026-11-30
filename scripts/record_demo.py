"""Record demo mode's fixture database with the real adapters.

Needs the keys in ``.env`` (model, OpenAI, Pinecone) and spends a few cents.
Run it as a module from the repo root (so ``app`` imports), then commit
``demo/fixture.db``. It indexes the PDF into a Pinecone namespace of its own
(``RECORDING_NAMESPACE``) and empties it on exit, so the Library's vectors
are never read or written::

    .venv/Scripts/python -m scripts.record_demo path/to/source.pdf

It records four Conversations through the real app: a plain teaching turn,
a ``search_sources`` turn over the given PDF, a Researcher run, and a Quiz
answered with one option and one free-text answer (a Grader run). Check each
in ``python -m app demo`` afterwards; re-run if the model strayed.
"""

import argparse
import asyncio
import json
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI

from app.core.config import LIBRARY_NAMESPACE, Settings
from app.core.container import Container, build_container
from app.core.ports import VectorStore
from app.main import create_app

FIXTURE = Path("demo/fixture.db")
# The recording's vectors live here, never in the User's Library; ``record``
# empties it before and after.
RECORDING_NAMESPACE = "demo-recording"
API = "/api/v1/conversations"
SOURCE_POLLS = 300
SOURCE_POLL_S = 2.0

# Each opens its own Conversation. Playback keys a run's first reply by its
# first User message, so these must stay distinct (``record`` checks).
TURNS = [
    "Explain gradient descent in two short paragraphs.",
    "Using my uploaded Source, what does it say about its main topic? Cite it.",
    "Please use your research tool to find out how transformers use attention,"
    " then summarise what it found.",
    "Teach me the chain rule briefly, then quiz me with exactly two questions:"
    " one multiple choice, and one that allows a free-text answer.",
]


def events(body: str) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    for frame in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in frame.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


async def wait_until_ingested(client: httpx.AsyncClient, source_id: str) -> None:
    """Poll the Library (there is no single-Source route) until the Source is
    ready.

    Raises ``RuntimeError`` when the Source is missing from the Library, its
    ingestion failed, or it is not ready after ``SOURCE_POLLS`` polls.
    """
    for _ in range(SOURCE_POLLS):
        response = await client.get("/api/v1/sources")
        response.raise_for_status()
        source = next((s for s in response.json() if s["id"] == source_id), None)
        if source is None:
            raise RuntimeError(f"Source {source_id} is not in the Library.")
        if source["status"] == "ready":
            return
        if source["status"] == "failed":
            raise RuntimeError(f"Ingestion failed: {source.get('error')}")
        await asyncio.sleep(SOURCE_POLL_S)
    raise RuntimeError("The Source was not ready in time.")


async def answer_quiz(
    client: httpx.AsyncClient, cid: str, pending: dict[str, Any]
) -> None:
    """One option for a multiple-choice question, free text where allowed."""
    answers: list[dict[str, Any]] = [
        {"text": "Multiply the outer derivative by the inner one."}
        if q.get("allow_free_text")
        else {"option": 0}
        for q in pending["quiz"]["questions"]
    ]
    response = await client.post(
        f"{API}/{cid}/quiz",
        json={"tool_use_id": pending["tool_use_id"], "answers": answers},
    )
    response.raise_for_status()


def running(app: FastAPI) -> AbstractAsyncContextManager[None]:
    """The app's lifespan, which ``httpx.ASGITransport`` never sends: create
    the tables on entry, release the tracer, vector store and database on
    exit. Starlette keeps it on the router; this is the one place that knows.
    """
    return app.router.lifespan_context(app)


async def empty(store: VectorStore, namespace: str) -> None:
    await store.delete(namespace, await store.list_ids(namespace))


async def record(
    container: Container,
    filename: str,
    pdf: bytes,
    turns: Sequence[str] = TURNS,
) -> None:
    """Upload ``pdf``, then hold one Conversation per turn, answering any Quiz.

    ``container`` must index into a namespace of its own
    (``RECORDING_NAMESPACE``), never the Library's: the fresh fixture's Chunk
    ids start at 1 and would overwrite the User's vectors with the same ids.
    That namespace is emptied before and after (a crashed run's leftovers
    would otherwise be searched), and the app's lifespan releases the tracer,
    vector store and database on exit, even when a turn fails.

    Raises ``ValueError`` before any call when the turns repeat or the
    namespace is the Library's.
    """
    if len(set(turns)) != len(turns):
        raise ValueError("Each turn's first User message must be distinct.")
    namespace = container.settings.vector_namespace
    if namespace == LIBRARY_NAMESPACE:
        raise ValueError(
            f"Record into a namespace of its own, not {LIBRARY_NAMESPACE!r}."
        )
    app = create_app(container)
    transport = httpx.ASGITransport(app=app)
    async with (
        running(app),
        httpx.AsyncClient(
            transport=transport, base_url="http://record", timeout=600
        ) as client,
    ):
        await empty(container.vector_store, namespace)
        try:
            upload = await client.post(
                "/api/v1/sources",
                files={"file": (filename, pdf, "application/pdf")},
            )
            upload.raise_for_status()
            await wait_until_ingested(client, upload.json()["id"])
            for text in turns:
                cid = (await client.post(API)).json()["id"]
                sent = await client.post(f"{API}/{cid}/messages", json={"text": text})
                sent.raise_for_status()
                pending = next(
                    (d for e, d in events(sent.text) if e == "quiz_pending"), None
                )
                if pending is not None:
                    await answer_quiz(client, cid, pending)
        finally:
            await empty(container.vector_store, namespace)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        prog="python -m scripts.record_demo",
        description=f"Record {FIXTURE.as_posix()} with the real adapters (paid calls).",
    )
    parser.add_argument("pdf", type=Path, help="the Source the turns search")
    source: Path = parser.parse_args().pdf
    FIXTURE.parent.mkdir(exist_ok=True)
    FIXTURE.unlink(missing_ok=True)
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{FIXTURE.as_posix()}",
        vector_namespace=RECORDING_NAMESPACE,
    )
    asyncio.run(record(build_container(settings), source.name, source.read_bytes()))
    print(f"Recorded {len(TURNS)} Conversations into {FIXTURE}.")
