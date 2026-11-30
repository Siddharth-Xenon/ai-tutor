"""Heading-aware chunking (pure).

Pages of markdown go in; chunks come out. The text is split on headings
first, so a chunk never spans two sections, then by size: paragraphs are
packed greedily up to ``MAX_TOKENS``, and each size-split chunk starts with
the last ``OVERLAP_TOKENS`` (about 15%) of the previous one. A section's last
chunk under ``MIN_TOKENS`` is merged up: the last two chunks are re-split at
the paragraph boundary that balances them best. A section shorter than
``MIN_TOKENS`` stays one small chunk, since chunks never span sections.

Token counts are an estimate (4/3 tokens per whitespace word), so no
tokenizer is needed offline. ``CHUNKER_VERSION`` changes whenever the output
for the same input would change, so ``reindex`` can tell stale chunks apart.
"""

import hashlib
import math
import re
from dataclasses import dataclass

from app.core.ports import ExtractedPage

CHUNKER_VERSION = "2"
MIN_TOKENS = 500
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


type _Unit = tuple[int, str]
"""(page, paragraph): the smallest piece of text the packer moves."""

type _Piece = tuple[str, list[_Unit]]
"""A chunk being packed: its overlap prefix and its own paragraphs."""


@dataclass(slots=True)
class _Section:
    heading_path: list[str]
    units: list[_Unit]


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


def _split_oversized(units: list[_Unit]) -> list[_Unit]:
    """Cut any paragraph too big to fit beside the overlap into equal word
    windows, so its last window is not a small remainder."""
    limit = _words_for(MAX_TOKENS - OVERLAP_TOKENS)
    result: list[_Unit] = []
    for page, text in units:
        words = text.split()
        if count_tokens(text) <= MAX_TOKENS - OVERLAP_TOKENS:
            result.append((page, text))
            continue
        window = math.ceil(len(words) / math.ceil(len(words) / limit))
        result.extend(
            (page, " ".join(words[i : i + window]))
            for i in range(0, len(words), window)
        )
    return result


def _text(piece: _Piece) -> str:
    prefix, units = piece
    return "\n\n".join(([prefix] if prefix else []) + [text for _, text in units])


def _overlap(text: str) -> str:
    """The end of ``text`` that the next size-split chunk starts with."""
    return " ".join(text.split()[-_words_for(OVERLAP_TOKENS) :])


def _pack(section: _Section) -> list[ChunkDraft]:
    pieces = _greedy(_split_oversized(section.units))
    if len(pieces) >= 2 and count_tokens(_text(pieces[-1])) < MIN_TOKENS:
        prefix, units = pieces[-2]
        pieces[-2:] = _rebalance(prefix, [*units, *pieces[-1][1]])
    return [
        _draft(piece[1][0][0], section.heading_path, _text(piece)) for piece in pieces
    ]


def _greedy(units: list[_Unit]) -> list[_Piece]:
    """Pack paragraphs in order, starting a new piece when one would overflow."""
    pieces: list[_Piece] = []
    prefix = ""
    current: list[_Unit] = []
    for unit in units:
        if current and count_tokens(_text((prefix, [*current, unit]))) > MAX_TOKENS:
            pieces.append((prefix, current))
            prefix, current = _overlap(_text((prefix, current))), []
        current.append(unit)
    if current:
        pieces.append((prefix, current))
    return pieces


def _rebalance(prefix: str, units: list[_Unit]) -> list[_Piece]:
    """Split ``units`` into two pieces at the paragraph boundary that makes the
    smaller one as large as possible, keeping both within ``MAX_TOKENS``.

    The greedy split is always one of the candidates, so a split exists. With
    very uneven paragraphs the best one may still leave a piece under
    ``MIN_TOKENS``.
    """
    best: tuple[int, list[_Piece]] | None = None
    for cut in range(1, len(units)):
        first: _Piece = (prefix, units[:cut])
        second: _Piece = (_overlap(_text(first)), units[cut:])
        sizes = count_tokens(_text(first)), count_tokens(_text(second))
        if max(sizes) <= MAX_TOKENS and (best is None or min(sizes) > best[0]):
            best = (min(sizes), [first, second])
    assert best is not None, "the greedy split always fits"
    return best[1]


def _draft(page: int, heading_path: list[str], text: str) -> ChunkDraft:
    return ChunkDraft(
        page=page,
        heading_path=list(heading_path),
        text=text,
        token_count=count_tokens(text),
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
    )
