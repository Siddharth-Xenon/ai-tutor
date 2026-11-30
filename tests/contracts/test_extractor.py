"""Seam 2: every ``Extractor`` reads pages in order, numbers them from 1, gives
image-only pages empty text, and raises ``ExtractionError`` on a broken file.
Runs against the fake and PyMuPDF (both offline)."""

from collections.abc import Callable
from pathlib import Path

import pymupdf
import pytest

from app.core.container import build_extractor
from app.core.exceptions import ExtractionError
from app.core.ports import Extractor
from tests.fakes.extractor import FakeExtractor, fake_document

type MakeDocument = Callable[[Path, list[str]], Path]


def _fake_document(directory: Path, pages: list[str]) -> Path:
    path = directory / "doc.pdf"
    path.write_bytes(fake_document(pages))
    return path


def _pdf_document(directory: Path, pages: list[str]) -> Path:
    document = pymupdf.open()
    for text in pages:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text, fontsize=11)  # pyright: ignore[reportUnknownMemberType]
    path = directory / "doc.pdf"
    document.save(path)  # pyright: ignore[reportUnknownMemberType]
    document.close()
    return path


IMPLEMENTATIONS = [
    pytest.param(FakeExtractor, _fake_document, id="fake"),
    pytest.param(build_extractor, _pdf_document, id="pymupdf"),
]


@pytest.mark.parametrize(("make_extractor", "make_document"), IMPLEMENTATIONS)
async def test_pages_are_numbered_from_one_in_order(
    tmp_path: Path,
    make_extractor: Callable[[], Extractor],
    make_document: MakeDocument,
) -> None:
    path = make_document(tmp_path, ["Alpha page", "Beta page"])

    pages = await make_extractor().extract(str(path))

    assert [p.number for p in pages] == [1, 2]
    assert "Alpha page" in pages[0].text
    assert "Beta page" in pages[1].text


@pytest.mark.parametrize(("make_extractor", "make_document"), IMPLEMENTATIONS)
async def test_a_page_without_text_comes_back_empty(
    tmp_path: Path,
    make_extractor: Callable[[], Extractor],
    make_document: MakeDocument,
) -> None:
    path = make_document(tmp_path, ["Words", ""])

    pages = await make_extractor().extract(str(path))

    assert [p.number for p in pages] == [1, 2]
    assert pages[1].text.strip() == ""


@pytest.mark.parametrize(("make_extractor", "make_document"), IMPLEMENTATIONS)
async def test_a_broken_file_raises_extraction_error(
    tmp_path: Path,
    make_extractor: Callable[[], Extractor],
    make_document: MakeDocument,
) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"this is not a pdf")

    with pytest.raises(ExtractionError):
        await make_extractor().extract(str(path))
