"""Loading agent prompts from ``app/prompts``."""

from functools import cache
from pathlib import Path

_PROMPTS = Path(__file__).resolve().parents[1] / "prompts"


@cache
def load_prompt(name: str) -> str:
    """Read ``app/prompts/<name>.md`` once. The text must stay byte-stable so
    the cached system prompt keeps hitting."""
    return (_PROMPTS / f"{name}.md").read_text(encoding="utf-8")
