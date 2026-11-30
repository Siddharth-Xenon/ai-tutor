"""Record demo mode's fixture database with the real adapters.

Needs the keys in ``.env`` (model, OpenAI, Pinecone) and spends a few cents.
Run from the repo root, then commit ``demo/fixture.db``::

    .venv/Scripts/python scripts/record_demo.py path/to/source.pdf

It records four Conversations through the real app: a plain teaching turn,
a ``search_sources`` turn over the given PDF, a Researcher run, and a Quiz
answered with one option and one free-text answer (a Grader run). Check each
in ``python -m app demo`` afterwards; re-run if the model strayed.
"""

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx

from app.core.config import Settings
from app.core.container import build_container
from app.main import create_app

FIXTURE = Path("demo/fixture.db")
API = "/api/v1/conversations"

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


async def main(filename: str, pdf: bytes) -> None:
    settings = Settings(database_url=f"sqlite+aiosqlite:///{FIXTURE.as_posix()}")
    container = build_container(settings)
    await container.database.create_all()
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://record", timeout=600
    ) as client:
        upload = await client.post(
            "/api/v1/sources",
            files={"file": (filename, pdf, "application/pdf")},
        )
        upload.raise_for_status()
        source_id = upload.json()["id"]
        for _ in range(300):
            source = (await client.get(f"/api/v1/sources/{source_id}")).json()
            if source["status"] in ("ready", "failed"):
                break
            await asyncio.sleep(2)
        for text in TURNS:
            cid = (await client.post(API)).json()["id"]
            sent = await client.post(f"{API}/{cid}/messages", json={"text": text})
            pending = next(
                (d for e, d in events(sent.text) if e == "quiz_pending"), None
            )
            if pending is None:
                continue
            answers: list[dict[str, Any]] = [
                {"text": "Multiply the outer derivative by the inner one."}
                if q.get("allow_free_text")
                else {"option": 0}
                for q in pending["quiz"]["questions"]
            ]
            await client.post(
                f"{API}/{cid}/quiz",
                json={"tool_use_id": pending["tool_use_id"], "answers": answers},
            )
    await container.database.dispose()
    # No lifespan runs under ASGITransport: flush any traces here.
    await asyncio.to_thread(container.tracer.shutdown)
    print(f"Recorded {len(TURNS)} Conversations into {FIXTURE}.")


if __name__ == "__main__":
    source = Path(sys.argv[1])
    FIXTURE.parent.mkdir(exist_ok=True)
    FIXTURE.unlink(missing_ok=True)
    asyncio.run(main(source.name, source.read_bytes()))
