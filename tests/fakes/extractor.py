"""Fake ``Extractor``: reads a tiny text format instead of PDF.

A fake document is ``FAKE-PDF\\n`` followed by pages separated by form feeds,
so a test can upload markdown and know exactly what the chunker will see.
Anything else is a broken file.
"""

from pathlib import Path

from app.core.exceptions import ExtractionError
from app.core.ports import ExtractedPage

MAGIC = b"FAKE-PDF\n"


def fake_document(pages: list[str]) -> bytes:
    """Bytes the fake reads back as ``pages``."""
    return MAGIC + "\f".join(pages).encode()


class FakeExtractor:
    def __init__(self) -> None:
        self.calls = 0
        # Raised once by the next call, then cleared (a transient failure).
        self.fail_next: Exception | None = None

    async def extract(self, path: str) -> list[ExtractedPage]:
        self.calls += 1
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        data = Path(path).read_bytes()  # noqa: ASYNC240  # tiny test files
        if not data.startswith(MAGIC):
            raise ExtractionError("Not a readable PDF.")
        texts = data[len(MAGIC) :].decode().split("\f")
        return [ExtractedPage(i, text) for i, text in enumerate(texts, start=1)]
