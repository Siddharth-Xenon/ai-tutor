"""``Extractor`` over PyMuPDF, producing markdown through ``pymupdf4llm``.

Options (checked against pymupdf4llm 2.2, closing the spec's open question):

- ``page_chunks=True``: one dict per page, so every chunk keeps its page
  number (``metadata["page_number"]``, 1-based).
- ``use_ocr=False``: v1 does not read image-only pages; they come back as
  empty text and ingestion notes them as skipped. OCR is v1.5.
- ``ignore_images=True``: no image files are written or embedded.
- ``show_progress=False``: no console output from a background task.

Headings come out as ``#`` lines (sized by font), which the chunker splits on.
Parsing is CPU-bound and blocking, so it runs in a worker thread.
"""

import asyncio
from typing import Any, cast

import pymupdf
import pymupdf4llm  # pyright: ignore[reportMissingTypeStubs]

from app.core.exceptions import ExtractionError
from app.core.ports import ExtractedPage


class PyMuPdfExtractor:
    async def extract(self, path: str) -> list[ExtractedPage]:
        return await asyncio.to_thread(_extract, path)


def _extract(path: str) -> list[ExtractedPage]:
    try:
        document = pymupdf.open(path)
    except Exception as exc:  # PyMuPDF raises several types for bad files
        raise ExtractionError("The file is not a readable PDF.") from exc
    try:
        page_count = cast(int, document.page_count)  # pyright: ignore[reportUnknownMemberType]
        if not document.is_pdf or page_count == 0:
            raise ExtractionError("The file is not a readable PDF.")
        pages = cast(
            list[dict[str, Any]],
            pymupdf4llm.to_markdown(  # pyright: ignore[reportUnknownMemberType]
                document,
                page_chunks=True,
                use_ocr=False,
                ignore_images=True,
                show_progress=False,
            ),
        )
        return [
            ExtractedPage(int(p["metadata"]["page_number"]), str(p["text"]))
            for p in pages
        ]
    finally:
        document.close()
