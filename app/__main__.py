"""``python -m app`` starts the server on http://127.0.0.1:8000.

``python -m app init`` creates the vector index (safe to rerun);
``python -m app reindex`` rebuilds Library vectors from SQLite;
``python -m app demo`` plays recorded Conversations back with no keys.
"""

import argparse
import asyncio
import shutil
from pathlib import Path

import uvicorn

from app.core.config import get_settings
from app.core.container import build_container


async def _init() -> None:
    container = build_container(get_settings())
    await container.reindex.init()
    print("Vector index ready.")


async def _reindex() -> None:
    container = build_container(get_settings())
    await container.database.create_all()
    report = await container.reindex.run()
    await container.database.dispose()
    print(
        f"Re-chunked {report.rechunked} Sources. "
        f"Embedded {report.embedded}, skipped {report.skipped} unchanged, "
        f"deleted {report.deleted} orphaned."
    )


FIXTURE = Path(__file__).resolve().parent.parent / "demo" / "fixture.db"


def _demo() -> None:
    """Serve a fresh copy of the committed fixture, so playback never
    changes the fixture itself."""
    from app.main import DEMO_DATABASE

    if not FIXTURE.exists():
        raise SystemExit(
            "No demo/fixture.db yet: record it with"
            " python -m scripts.record_demo path/to/source.pdf."
        )
    DEMO_DATABASE.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE, DEMO_DATABASE)
    print("Demo mode: open http://127.0.0.1:8000 (no API keys needed).")
    uvicorn.run("app.main:create_demo_app", factory=True, host="127.0.0.1", port=8000)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app")
    parser.add_argument(
        "command", nargs="?", choices=["serve", "init", "reindex", "demo"]
    )
    command = parser.parse_args().command or "serve"
    if command == "init":
        asyncio.run(_init())
    elif command == "reindex":
        asyncio.run(_reindex())
    elif command == "demo":
        _demo()
    else:
        uvicorn.run("app.main:create_app", factory=True, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
