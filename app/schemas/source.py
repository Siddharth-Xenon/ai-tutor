"""Egress shape for Sources (uploads arrive as multipart form data)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    status: Literal["processing", "ready", "failed"]
    error: str | None
    page_count: int | None
    skipped_pages: list[int]
    chunk_count: int
    created_at: datetime
