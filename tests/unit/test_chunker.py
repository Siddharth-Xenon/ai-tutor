"""Seam 3: the chunker as input tables (pure: pages in, chunks out)."""

import hashlib
import itertools

import pytest

from app.core.ports import ExtractedPage
from app.services.rag.chunker import (
    CHUNKER_VERSION,
    MAX_TOKENS,
    MIN_TOKENS,
    chunk_pages,
    count_tokens,
)

type Expected = list[tuple[int, list[str], str]]


def words(n: int, word: str = "word") -> str:
    return " ".join([word] * n)


HEADING_CASES: list[tuple[list[ExtractedPage], Expected]] = [
    # Each heading starts a new chunk; the path nests by heading level.
    (
        [ExtractedPage(1, "# Intro\n\nHello there.\n\n## Setup\n\nInstall it.")],
        [
            (1, ["Intro"], "Hello there."),
            (1, ["Intro", "Setup"], "Install it."),
        ],
    ),
    # A heading path carries across pages; each chunk keeps its own page.
    (
        [
            ExtractedPage(1, "# Ch 1\n\nFirst page."),
            ExtractedPage(2, "Second page.\n\n# Ch 2\n\nThird."),
        ],
        [
            (1, ["Ch 1"], "First page.\n\nSecond page."),
            (2, ["Ch 2"], "Third."),
        ],
    ),
    # A sibling heading replaces the deeper one; text before any heading
    # has an empty path.
    (
        [ExtractedPage(3, "Preface.\n\n# A\n\n## B\n\nb.\n\n## C\n\nc.")],
        [
            (3, [], "Preface."),
            (3, ["A", "B"], "b."),
            (3, ["A", "C"], "c."),
        ],
    ),
    # Image-only (empty) pages produce nothing.
    ([ExtractedPage(1, ""), ExtractedPage(2, "  \n")], []),
]


@pytest.mark.parametrize(("pages", "expected"), HEADING_CASES)
def test_splits_on_headings_first(
    pages: list[ExtractedPage], expected: Expected
) -> None:
    chunks = chunk_pages(pages)

    assert [(c.page, c.heading_path, c.text) for c in chunks] == expected


def test_every_chunk_carries_token_count_hash_and_version() -> None:
    (chunk,) = chunk_pages([ExtractedPage(1, "# T\n\nfour words of text")])

    assert chunk.token_count == count_tokens("four words of text")
    assert chunk.content_hash == hashlib.sha256(b"four words of text").hexdigest()
    assert chunk.chunker_version == CHUNKER_VERSION


@pytest.mark.parametrize(
    ("text", "tokens"),
    [("", 0), ("one", 2), ("three little words", 4), (words(600), 800)],
)
def test_token_count_is_about_four_thirds_of_words(text: str, tokens: int) -> None:
    assert count_tokens(text) == tokens


def overlap_tokens(previous: str, current: str) -> int:
    before, after = previous.split(), current.split()
    longest = max(
        (k for k in range(1, len(after) + 1) if before[-k:] == after[:k]), default=0
    )
    return count_tokens(" ".join(after[:longest]))


def test_long_section_splits_by_size_with_overlap() -> None:
    # 30 paragraphs of 100 words each: ~4000 tokens in one section.
    paragraphs = [words(100, f"p{i}") for i in range(30)]
    pages = [ExtractedPage(1, "# Big\n\n" + "\n\n".join(paragraphs))]

    chunks = chunk_pages(pages)

    assert len(chunks) > 1
    assert all(c.heading_path == ["Big"] for c in chunks)
    assert all(c.token_count <= 800 for c in chunks)
    assert all(c.token_count >= 500 for c in chunks[:-1])
    for previous, current in itertools.pairwise(chunks):
        # Roughly 15% of the previous chunk reappears at the start of the next.
        assert 0.10 <= overlap_tokens(previous.text, current.text) / 800 <= 0.20


def test_one_huge_paragraph_is_split_by_words() -> None:
    chunks = chunk_pages([ExtractedPage(5, words(2000))])

    assert len(chunks) >= 3
    assert all(c.page == 5 for c in chunks)
    assert all(c.token_count <= 800 for c in chunks)


def test_size_split_chunk_takes_the_page_its_new_text_starts_on() -> None:
    pages = [
        ExtractedPage(1, "# S\n\n" + words(400, "a")),
        ExtractedPage(2, words(400, "b")),
    ]

    chunks = chunk_pages(pages)

    assert [c.page for c in chunks] == [1, 2]


def test_a_small_section_tail_is_merged_up_to_the_minimum() -> None:
    # Seven 100-word paragraphs: packing greedily leaves a ~250-token tail.
    paragraphs = [words(100, f"p{i}") for i in range(7)]
    pages = [ExtractedPage(1, "# S\n\n" + "\n\n".join(paragraphs))]

    chunks = chunk_pages(pages)

    assert len(chunks) == 2
    assert all(MIN_TOKENS <= c.token_count <= MAX_TOKENS for c in chunks)
    # Nothing is lost: the last paragraph is still in the last chunk.
    assert chunks[-1].text.endswith(paragraphs[-1])


def test_a_huge_paragraph_tail_is_merged_up_to_the_minimum() -> None:
    # 1600 words cut into fixed windows would leave a ~200-token tail.
    chunks = chunk_pages([ExtractedPage(1, words(1600))])

    assert all(MIN_TOKENS <= c.token_count <= MAX_TOKENS for c in chunks)
