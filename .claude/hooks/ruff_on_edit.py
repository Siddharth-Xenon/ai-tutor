"""PostToolUse hook: format and lint the Python file Claude just edited.

Runs ``ruff format`` then ``ruff check --fix`` on that one file. Whatever ruff
cannot fix is written to stderr with exit code 2, which Claude Code feeds back
to Claude so it fixes the problem in the same turn. Any other file is ignored.

It also records that this session edited Python (a marker file named after the
session id), which is how the Stop hook knows whose turn it may block.
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / ".venv" / ("Scripts" if sys.platform == "win32" else "bin")
RUFF = BIN / ("ruff.exe" if sys.platform == "win32" else "ruff")
SKIP_DIRS = {".venv", "data", "__pycache__"}
# Shared with check_on_stop.py; inside .venv, so already gitignored.
SESSIONS = ROOT / ".venv" / ".claude-python-sessions"
SOURCE_DIRS = {"app", "tests", "evals"}  # what the Stop hook checks


def mark_session(session_id: str) -> None:
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_")
    if safe:
        SESSIONS.mkdir(parents=True, exist_ok=True)
        (SESSIONS / safe).touch()


def main() -> int:
    payload = json.load(sys.stdin)
    raw = (payload.get("tool_input") or {}).get("file_path")
    if not raw:
        return 0
    path = Path(raw).resolve()
    if path.suffix != ".py" or not path.is_file():
        return 0
    try:
        rel = path.relative_to(ROOT)
    except ValueError:
        return 0  # outside this project
    if SKIP_DIRS.intersection(rel.parts):
        return 0
    if rel.parts[0] in SOURCE_DIRS:
        mark_session(str(payload.get("session_id") or ""))
    if not RUFF.is_file():
        print(
            f"ruff not found at {RUFF}; run: python -m venv .venv && "
            ".venv/Scripts/python -m pip install -r requirements-dev.txt",
            file=sys.stderr,
        )
        return 0  # tooling missing is the user's problem, not Claude's edit

    def ruff(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(RUFF), *args, str(rel)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    ruff("format", "--quiet")
    result = ruff("check", "--fix", "--quiet", "--output-format", "concise")
    if result.returncode == 0:
        return 0
    print(
        f"ruff found problems it could not fix in {rel.as_posix()}:\n"
        f"{result.stdout.strip()}{result.stderr.strip()}",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
