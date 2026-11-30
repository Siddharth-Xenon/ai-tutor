"""Stop hook: run ruff, pyright (strict) and import-linter before Claude finishes.

It blocks only the session that edited Python. Several sessions can work in
this folder at once, so a session that only touched config or docs must not be
held up by another session's half-finished code. ruff_on_edit.py records each
session that edits a .py file under app/, tests/ or evals/.

- A session that edited Python: on failure it exits 2 with the errors on
  stderr, so Claude keeps working to fix them. It blocks once per stop: if
  Claude stops again while already continuing because of this hook
  (``stop_hook_active``) and the checks still fail, it lets the stop through
  and tells the user instead, so a problem Claude cannot fix never loops.
- Any other session: on failure it only shows the user a one-line warning,
  once per state of the code, and never blocks.

The checks are skipped when no Python file or pyproject.toml changed since the
last run, so turns that touch no code cost nothing. Files written through Bash
skip the edit hook, so they do not count as this session's edits.
"""

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VENV = ROOT / ".venv"
BIN = VENV / ("Scripts" if sys.platform == "win32" else "bin")
EXE = ".exe" if sys.platform == "win32" else ""
# All state lives inside .venv, so it is already gitignored.
PASSED = VENV / ".claude-stop-check"  # fingerprint of the last passing run
WARNED = VENV / ".claude-stop-warned"  # fingerprint last warned about
SESSIONS = VENV / ".claude-python-sessions"  # written by ruff_on_edit.py
SESSION_TTL_SECONDS = 7 * 24 * 3600
SOURCE_DIRS = ("app", "tests", "evals")
MAX_LINES = 60


def fingerprint() -> str:
    digest = hashlib.sha256()
    files = [ROOT / "pyproject.toml"]
    for name in SOURCE_DIRS:
        files.extend(sorted((ROOT / name).rglob("*.py")))
    for f in files:
        if f.is_file():
            stat = f.stat()
            digest.update(f"{f}|{stat.st_mtime_ns}|{stat.st_size}\n".encode())
    return digest.hexdigest()


def edited_python(session_id: str) -> bool:
    """True if ruff_on_edit.py recorded this session; prunes stale records."""
    if not SESSIONS.is_dir():
        return False
    cutoff = time.time() - SESSION_TTL_SECONDS
    for marker in SESSIONS.iterdir():
        if marker.stat().st_mtime < cutoff:
            marker.unlink(missing_ok=True)
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_")
    return bool(safe) and (SESSIONS / safe).is_file()


def read(path: Path) -> str:
    return path.read_text() if path.is_file() else ""


def run(tool: str, *args: str) -> tuple[bool, str]:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [str(BIN / f"{tool}{EXE}"), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    lines = (result.stdout + result.stderr).strip().splitlines()
    if len(lines) > MAX_LINES:
        lines = [*lines[:MAX_LINES], f"... {len(lines) - MAX_LINES} more lines"]
    return result.returncode == 0, "\n".join(lines)


def run_checks() -> dict[str, str]:
    """Run every check; return {tool name: report} for the ones that failed."""
    failures: dict[str, str] = {}
    # Whole tree: catches files changed through Bash, which skip the edit hook.
    ok, out = run("ruff", "check", "--output-format", "concise", ".")
    if not ok:
        failures["ruff"] = f"ruff failed:\n{out}"
    ok, out = run("pyright")
    if not ok:
        failures["pyright"] = f"pyright (strict) failed:\n{out}"
    ok, out = run("lint-imports", "--no-cache")
    if not ok:
        tail = out.split("Contracts\n---------", 1)[-1].strip()
        failures["import-linter"] = (
            "import-linter: a dependency rule from docs/project-structure.md "
            f"is broken:\n{tail}"
        )
    return failures


def main() -> int:
    payload = json.load(sys.stdin)
    if not (BIN / f"pyright{EXE}").is_file():
        return 0  # tooling not installed; nothing to enforce

    owns_python = edited_python(str(payload.get("session_id") or ""))
    current = fingerprint()
    if read(PASSED) == current:
        return 0
    if not owns_python and read(WARNED) == current:
        return 0  # already warned about this exact state of the code

    failures = run_checks()
    if not failures:
        PASSED.write_text(current)
        return 0

    if not owns_python:
        WARNED.write_text(current)
        names = ", ".join(failures)
        message = (
            f"Static checks fail ({names}) in Python this session did not edit; "
            "not blocking. Another session or uncommitted work is likely mid-change."
        )
        print(json.dumps({"systemMessage": message}))
        return 0

    report = "\n\n".join(failures.values())
    if payload.get("stop_hook_active"):
        print(json.dumps({"systemMessage": f"Checks still failing:\n{report}"}))
        return 0
    print(f"Fix these before finishing:\n\n{report}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
