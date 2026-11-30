"""Heading-aware chunking (pure).

Pages of markdown go in; chunks come out. The text is split on headings
first, so a chunk never spans two sections, then by size: paragraphs are
packed greedily up to ``MAX_TOKENS``, and each size-split chunk starts with
the last ``OVERLAP_TOKENS`` (about 15%) of the previous one.

Token counts are an estimate (4/3 tokens per whitespace word), so no
tokenizer is needed offline. ``CHUNKER_VERSION`` changes whenever the output
for the same input would change, so ``reindex`` can tell stale chunks apart.
"""

import hashlib
import math
import re
from dataclasses import dataclass

from app.core.ports import ExtractedPage

CHUNKER_VERSION = "1"
MAX_TOKENS = 800
OVERLAP_TOKENS = 120  # 15% of MAX_TOKENS

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    """One chunk before it is stored. ``page`` is where its new text starts."""

    page: int
    heading_path: list[str]
    text: str
    token_count: int
    content_hash: str
    chunker_version: str = CHUNKER_VERSION


@dataclass(slots=True)
class _Section:
    heading_path: list[str]
    units: list[tuple[int, str]]  # (page, paragraph)


def count_tokens(text: str) -> int:
    """Estimated tokens: 4/3 per whitespace-separated word, rounded up."""
    return math.ceil(len(text.split()) * 4 / 3)


def _words_for(tokens: int) -> int:
    return tokens * 3 // 4


def chunk_pages(pages: list[ExtractedPage]) -> list[ChunkDraft]:
    """Split extracted pages into chunks; empty pages contribute nothing."""
    chunks: list[ChunkDraft] = []
    for section in _sections(pages):
        chunks.extend(_pack(section))
    return chunks


def _sections(pages: list[ExtractedPage]) -> list[_Section]:
    sections: list[_Section] = [_Section([], [])]
    path: list[tuple[int, str]] = []  # (level, title)
    for page in pages:
        paragraph: list[str] = []
        for line in page.text.splitlines():
            heading = _HEADING.match(line.strip())
            if heading:
                _flush(paragraph, page.number, sections[-1])
                level = len(heading.group(1))
                title = heading.group(2).strip("* ").strip()
                path = [(lvl, t) for lvl, t in path if lvl < level]
                path.append((level, title))
                sections.append(_Section([t for _, t in path], []))
            elif line.strip():
                paragraph.append(line.rstrip())
            else:
                _flush(paragraph, page.number, sections[-1])
        _flush(paragraph, page.number, sections[-1])
    return [s for s in sections if s.units]


def _flush(paragraph: list[str], page: int, section: _Section) -> None:
    """Move the buffered lines into ``section`` as one paragraph."""
    text = "\n".join(paragraph).strip()
    if text:
        section.units.append((page, text))
    paragraph.clear()


def _split_oversized(units: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Cut any paragraph too big to fit beside the overlap into word windows."""
    window = _words_for(MAX_TOKENS - OVERLAP_TOKENS)
    result: list[tuple[int, str]] = []
    for page, text in units:
        words = text.split()
        if count_tokens(text) <= MAX_TOKENS - OVERLAP_TOKENS:
            result.append((page, text))
            continue
        result.extend(
            (page, " ".join(words[i : i + window]))
            for i in range(0, len(words), window)
        )
    return result


def _pack(section: _Section) -> list[ChunkDraft]:
    chunks: list[ChunkDraft] = []
    prefix = ""
    current: list[tuple[int, str]] = []

    def text_of(units: list[tuple[int, str]]) -> str:
        parts = ([prefix] if prefix else []) + [text for _, text in units]
        return "\n\n".join(parts)

    def emit() -> None:
        nonlocal prefix
        text = text_of(current)
        chunks.append(_draft(current[0][0], section.heading_path, text))
        prefix = " ".join(text.split()[-_words_for(OVERLAP_TOKENS) :])
        current.clear()

    for unit in _split_oversized(section.units):
        if current and count_tokens(text_of([*current, unit])) > MAX_TOKENS:
            emit()
        current.append(unit)
    if current:
        emit()
    return chunks


def _draft(page: int, heading_path: list[str], text: str) -> ChunkDraft:
    return ChunkDraft(
        page=page,
        heading_path=list(heading_path),
        text=text,
        token_count=count_tokens(text),
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
    )
