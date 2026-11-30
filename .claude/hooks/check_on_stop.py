"""Stop hook: run ruff, pyright (strict) and import-linter before Claude finishes.

On failure it exits 2 with the errors on stderr, so Claude Code makes Claude
keep working to fix them. It blocks once per stop: if Claude stops again while
already continuing because of this hook (``stop_hook_active``) and the checks
still fail, it lets the stop through and tells the user instead, so a problem
Claude cannot fix never loops forever.

The checks are skipped when no Python file or pyproject.toml changed since the
last passing run, so turns that touch no code cost nothing.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VENV = ROOT / ".venv"
BIN = VENV / ("Scripts" if sys.platform == "win32" else "bin")
EXE = ".exe" if sys.platform == "win32" else ""
STAMP = VENV / ".claude-stop-check"  # inside .venv, so already gitignored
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


def main() -> int:
    payload = json.load(sys.stdin)
    if not (BIN / f"pyright{EXE}").is_file():
        return 0  # tooling not installed; nothing to enforce

    current = fingerprint()
    if STAMP.is_file() and STAMP.read_text() == current:
        return 0

    failures: list[str] = []
    # Whole tree: catches files changed through Bash, which skip the edit hook.
    ok, out = run("ruff", "check", "--output-format", "concise", ".")
    if not ok:
        failures.append(f"ruff failed:\n{out}")
    ok, out = run("pyright")
    if not ok:
        failures.append(f"pyright (strict) failed:\n{out}")
    ok, out = run("lint-imports", "--no-cache")
    if not ok:
        tail = out.split("Contracts\n---------", 1)[-1].strip()
        failures.append(
            "import-linter: a dependency rule from docs/project-structure.md "
            f"is broken:\n{tail}"
        )

    if not failures:
        STAMP.write_text(current)
        return 0
    report = "\n\n".join(failures)
    if payload.get("stop_hook_active"):
        print(json.dumps({"systemMessage": f"Checks still failing:\n{report}"}))
        return 0
    print(f"Fix these before finishing:\n\n{report}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
