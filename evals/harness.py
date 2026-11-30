"""The shared eval harness: datasets, run workspaces and run records.

Every run gets its own directory under ``evals/runs/`` (gitignored) holding
``run.json``: config, git commit, model IDs, dataset hash, prompt versions,
per-item results, tokens and cost. Only the result table each experiment
renders is committed, under ``evals/results/``.
"""

import contextlib
import hashlib
import json
import subprocess
import tempfile
from collections.abc import AsyncGenerator, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.database import Database

ROOT = Path(__file__).resolve().parents[1]
GOLDENS = ROOT / "evals" / "goldens"
RUNS = ROOT / "evals" / "runs"
RESULTS = ROOT / "evals" / "results"
PROMPTS = ROOT / "app" / "prompts"


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prompt_versions(names: Iterable[str]) -> dict[str, str]:
    """A short content hash per prompt file, so a run names the prompt it used."""
    return {name: sha256_of(PROMPTS / f"{name}.md")[:12] for name in names}


def git_commit() -> str:
    """The commit the run was made from, marked ``-dirty`` with local changes."""
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return "unknown"
    return f"{sha}-dirty" if dirty else sha


def new_run_dir(runs_root: Path, experiment: str) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    run_dir = runs_root / f"{experiment}-{stamp}"
    run_dir.mkdir(parents=True)
    return run_dir


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_record(run_dir: Path, record: dict[str, Any]) -> None:
    (run_dir / "run.json").write_text(
        json.dumps(record, indent=2, default=str), encoding="utf-8"
    )


@contextlib.asynccontextmanager
async def temporary_database() -> AsyncGenerator[Database]:
    """A fresh SQLite database for one run, deleted afterwards; the User's
    database is never touched."""
    with tempfile.TemporaryDirectory(prefix="eval-") as folder:
        database = Database(f"sqlite+aiosqlite:///{Path(folder) / 'eval.db'}")
        await database.create_all()
        try:
            yield database
        finally:
            await database.dispose()
