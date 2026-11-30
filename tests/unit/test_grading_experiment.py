"""Experiment 1 plumbing with a scripted model: no real API is called."""

import json
from pathlib import Path
from typing import Any

from app.core.config import Settings
from evals.experiments.grading import run_experiment
from tests.fakes.model import ScriptedModelClient, ScriptedReply, ToolCall


def item(id_: str, split: str, label: str | None) -> dict[str, Any]:
    return {
        "id": id_,
        "split": split,
        "concept": "learning rate",
        "question": "Why can a high learning rate diverge?",
        "reference_answer": "Each step overshoots the minimum.",
        "answer": f"answer {id_}",
        "label": label,
        "misconception": None,
        "kind": "clear_correct",
        "teaching_context": "Too large a step jumps past the minimum.",
    }


def accept() -> ScriptedReply:
    return ScriptedReply(
        "", tool_calls=[ToolCall("submit_grade", {"correct": True, "feedback": "ok"})]
    )


async def test_reported_run_scores_labelled_test_items_and_saves_the_run(
    tmp_path: Path,
) -> None:
    goldens = tmp_path / "grading.jsonl"
    rows = [
        item("a-1", "test", "correct"),
        item("a-2", "test", "incorrect"),
        item("a-3", "test", None),
        item("a-4", "dev", "correct"),
    ]
    goldens.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    model = ScriptedModelClient([accept() for _ in range(3 * 3 * 2)])
    results = tmp_path / "experiment-1.md"

    run_dir = await run_experiment(
        model,
        Settings(_env_file=None),  # pyright: ignore[reportCallIssue]
        goldens=goldens,
        split="test",
        repeats=3,
        runs_root=tmp_path / "runs",
        results_path=results,
        concurrency=1,
    )

    assert len(model.requests) == 18
    assert {len(r.messages) for r in model.requests} == {1, 3}
    assert {r.model for r in model.requests} == {"claude-opus-5-5", "claude-haiku-5-5"}

    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert record["split"] == "test"
    assert record["dataset_sha256"]
    assert record["git_commit"]
    assert "grader" in record["prompt_versions"]
    assert set(record["arms"]) == {"isolated", "in_context", "haiku"}
    isolated = record["arms"]["isolated"]
    assert isolated["model"] == "claude-opus-5-5"
    assert [r["id"] for r in isolated["items"]] == ["a-1", "a-2"] * 3
    assert isolated["usage"]["output_tokens"] == 6 * 300
    assert isolated["cost_usd"] > 0

    table = results.read_text(encoding="utf-8")
    assert "False-accept rate" in table
    assert "1.00 [1.00, 1.00] (n=1)" in table  # every wrong answer was accepted
    assert "no measurable difference" in table


async def test_dev_run_writes_no_results_file(tmp_path: Path) -> None:
    goldens = tmp_path / "grading.jsonl"
    goldens.write_text(json.dumps(item("a-4", "dev", "correct")), encoding="utf-8")
    model = ScriptedModelClient([accept() for _ in range(3)])
    results = tmp_path / "experiment-1.md"

    await run_experiment(
        model,
        Settings(_env_file=None),  # pyright: ignore[reportCallIssue]
        goldens=goldens,
        split="dev",
        repeats=1,
        runs_root=tmp_path / "runs",
        results_path=results,
        concurrency=1,
    )

    assert not results.exists()
