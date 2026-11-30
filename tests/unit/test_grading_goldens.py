"""Format and balance checks for the draft of ``evals/goldens/grading.jsonl``.

The draft feeds Experiment 1. ``label`` and ``misconception`` are the author's ground
truth and must stay empty (``null``) until the author labels each item.
"""

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

GRADING_PATH: Path = (
    Path(__file__).resolve().parents[2] / "evals" / "goldens" / "grading.jsonl"
)
KINDS: set[str] = {
    "clear_correct",
    "clear_wrong",
    "partly_right",
    "right_words_wrong_idea",
    "unusual_words_right_idea",
}
HARD_KINDS: set[str] = {
    "partly_right",
    "right_words_wrong_idea",
    "unusual_words_right_idea",
}
REQUIRED_TEXT: tuple[str, ...] = (
    "id",
    "question",
    "reference_answer",
    "answer",
    "teaching_context",
)


@pytest.fixture(scope="module")
def items() -> list[dict[str, Any]]:
    lines = GRADING_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_about_120_items_split_40_dev_80_test(items: list[dict[str, Any]]) -> None:
    splits = Counter(item["split"] for item in items)
    assert splits == {"dev": 40, "test": 80}


def test_ids_are_unique(items: list[dict[str, Any]]) -> None:
    ids = [item["id"] for item in items]
    assert len(ids) == len(set(ids))


def test_every_item_has_required_text_fields(items: list[dict[str, Any]]) -> None:
    for item in items:
        for field in REQUIRED_TEXT:
            value = item.get(field)
            assert isinstance(value, str), (item.get("id"), field)
            assert value.strip(), (item.get("id"), field)


def test_all_kinds_covered_and_hard_kinds_well_represented(
    items: list[dict[str, Any]],
) -> None:
    kinds = Counter(item["kind"] for item in items)
    assert set(kinds) == KINDS
    assert sum(kinds[k] for k in HARD_KINDS) >= len(items) / 2
    for split in ("dev", "test"):
        assert {i["kind"] for i in items if i["split"] == split} == KINDS


def test_label_and_misconception_left_empty(items: list[dict[str, Any]]) -> None:
    for item in items:
        assert "label" in item, item["id"]
        assert item["label"] is None, item["id"]
        assert "misconception" in item, item["id"]
        assert item["misconception"] is None, item["id"]


def test_no_concept_leaks_across_splits(items: list[dict[str, Any]]) -> None:
    by_concept: dict[str, set[str]] = {}
    for item in items:
        by_concept.setdefault(item["concept"], set()).add(item["split"])
    assert all(len(splits) == 1 for splits in by_concept.values())
