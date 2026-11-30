"""Experiment 1: is the Grader right, and does isolating it matter?

Arms, each run on the same items:

- ``isolated``: the shipped Grader exactly as the app builds it from
  ``Settings`` (spec, prompt, model, effort, forced tool and code-built
  brief), with the reference answer supplied.
- ``in_context``: the same grading request appended to the teaching
  Conversation that led to the question. Exists only in the eval.
- ``cheap``: the shipped Grader on ``Settings.grader_cheap_model``.

Every arm goes to the provider in ``Settings.model_base_url``; to compare
Claude models, point that and the model settings at Anthropic.

Only items the author has labelled are scored. ``--split dev`` is for tuning
and writes nothing committed; ``--split test`` is the reported run and writes
``evals/results/experiment-1.md``. A run whose verdict failed (no valid
``submit_grade``) counts as "not correct", as the app would not move Mastery.

Usage::

    python -m evals.experiments.grading --split dev --limit 4 --repeats 1
    python -m evals.experiments.grading --split test
"""

import argparse
import asyncio
import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from app.core.ports import ApiMessage, ContentBlock, ModelClient
from app.services.agent.events import ToolCallEvent
from app.services.agent.loop import AgentLoop
from app.services.agent.spec import AgentSpec
from app.services.agent.usage import RequestMetadata
from app.services.learning.grader import (
    SUBMIT_GRADE,
    GradeVerdict,
    grader_spec,
    grading_brief,
)
from evals import harness
from evals.stats import (
    Interval,
    bootstrap,
    bootstrap_interval,
    cohen_kappa,
    paired_difference,
    verdict_flip_rate,
)

EXPERIMENT = "experiment-1"


@dataclass(frozen=True, slots=True)
class Arm:
    name: str
    spec: AgentSpec
    isolated: bool
    title: str


def arms(settings: Settings) -> tuple[Arm, ...]:
    """The arms, built from ``settings`` so the baseline is the shipped Grader."""
    shipped = grader_spec(settings)
    cheap = dataclasses.replace(shipped, model=settings.grader_cheap_model)
    return (
        Arm("isolated", shipped, True, f"Shipped Grader (isolated, {shipped.model})"),
        Arm("in_context", shipped, False, f"In-context grading ({shipped.model})"),
        Arm("cheap", cheap, True, f"Isolated Grader on {cheap.model}"),
    )


BASELINE = "isolated"


class GradingItem(BaseModel):
    """One line of ``evals/goldens/grading.jsonl``."""

    id: str
    split: Literal["dev", "test"]
    concept: str
    question: str
    reference_answer: str
    answer: str
    label: Literal["correct", "incorrect"] | None
    misconception: str | None = None
    kind: str
    teaching_context: str


@dataclass(slots=True)
class ItemResult:
    id: str
    repeat: int
    label: bool
    verdict: bool | None
    """``None`` when the run produced no valid verdict."""
    misconception: str | None
    usage: dict[str, int]
    cost_usd: float


class _Recorder:
    """The loop's ``MessageSink``: keeps usage and cost, stores nothing."""

    def __init__(self) -> None:
        self.usage: dict[str, int] = {}
        self.cost_usd = 0.0

    async def assistant(
        self, content: list[ContentBlock], metadata: RequestMetadata
    ) -> None:
        for key, value in metadata.usage.items():
            self.usage[key] = self.usage.get(key, 0) + value
        self.cost_usd += metadata.cost_usd or 0.0

    async def tool_results(self, content: list[ContentBlock]) -> None:
        return None

    async def pause(self, call: ContentBlock, held: list[ContentBlock]) -> None:
        raise RuntimeError("The Grader cannot pause")


def history_for(arm: Arm, item: GradingItem) -> list[ApiMessage]:
    """The isolated Grader sees only its brief; in-context grading sees the
    teaching exchange first, then the same brief."""
    brief = grading_brief(
        item.concept, item.question, item.reference_answer, item.answer
    )
    request: ApiMessage = {"role": "user", "content": [{"type": "text", "text": brief}]}
    if arm.isolated:
        return [request]
    return [
        {
            "role": "user",
            "content": [{"type": "text", "text": f"Teach me about {item.concept}."}],
        },
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": item.teaching_context},
                {"type": "text", "text": f"Quiz: {item.question}"},
            ],
        },
        request,
    ]


async def grade(
    loop: AgentLoop, spec: AgentSpec, arm: Arm, item: GradingItem, repeat: int
) -> ItemResult:
    recorder = _Recorder()
    verdict: GradeVerdict | None = None
    async for event in loop.run(spec, history_for(arm, item), recorder):
        if isinstance(event, ToolCallEvent) and event.tool == SUBMIT_GRADE:
            try:
                verdict = GradeVerdict.model_validate(event.input)
            except ValidationError:
                verdict = None
    return ItemResult(
        id=item.id,
        repeat=repeat,
        label=item.label == "correct",
        verdict=None if verdict is None else verdict.correct,
        misconception=None if verdict is None else verdict.misconception,
        usage=recorder.usage,
        cost_usd=recorder.cost_usd,
    )


async def run_arm(
    model_client: ModelClient,
    settings: Settings,
    arm: Arm,
    items: Sequence[GradingItem],
    repeats: int,
    concurrency: int,
) -> list[ItemResult]:
    """Every item, ``repeats`` times; results ordered by repeat, then item."""
    loop = AgentLoop(model_client, settings.prices)
    gate = asyncio.Semaphore(concurrency)

    async def one(item: GradingItem, repeat: int) -> ItemResult:
        async with gate:
            return await grade(loop, arm.spec, arm, item, repeat)

    return list(
        await asyncio.gather(*(one(item, r) for r in range(repeats) for item in items))
    )


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------
def _accepted(result: ItemResult) -> bool:
    return result.verdict is True


def _per_item(results: Sequence[ItemResult]) -> dict[str, list[ItemResult]]:
    grouped: dict[str, list[ItemResult]] = {}
    for result in results:
        grouped.setdefault(result.id, []).append(result)
    return grouped


def _share(results: Sequence[ItemResult], hit: bool) -> float:
    """Per item, the share of repeats where ``accepted == label`` equals ``hit``."""
    return sum((_accepted(r) == r.label) == hit for r in results) / len(results)


@dataclass(frozen=True, slots=True)
class ArmScores:
    """Per-item scores in a fixed item order, so arms pair up."""

    agreement: list[float]
    accepted_wrong: list[float]
    """Over wrong answers only: share of repeats accepted."""
    rejected_right: list[float]
    """Over right answers only: share of repeats rejected."""
    pairs: list[list[tuple[bool, bool]]]
    """Per item, (verdict, label) for each repeat, for kappa. Kept grouped so
    the bootstrap resamples items: an item's repeats are not independent."""
    flip_rate: float
    failures: int


def score(results: Sequence[ItemResult], order: Sequence[str]) -> ArmScores:
    grouped = _per_item(results)
    agreement = [_share(grouped[i], True) for i in order]
    wrong = [i for i in order if not grouped[i][0].label]
    right = [i for i in order if grouped[i][0].label]
    repeats = max(len(g) for g in grouped.values())
    return ArmScores(
        agreement=agreement,
        accepted_wrong=[
            sum(map(_accepted, grouped[i])) / len(grouped[i]) for i in wrong
        ],
        rejected_right=[
            sum(not _accepted(r) for r in grouped[i]) / len(grouped[i]) for i in right
        ],
        pairs=[[(_accepted(r), r.label) for r in grouped[i]] for i in order],
        flip_rate=verdict_flip_rate(
            [[_accepted(grouped[i][k]) for i in order] for k in range(repeats)]
        ),
        failures=sum(r.verdict is None for r in results),
    )


def _kappa(items: Sequence[Sequence[tuple[bool, bool]]]) -> float:
    """Kappa over every run of ``items``; a cluster bootstrap resamples these."""
    pairs = [pair for item in items for pair in item]
    return cohen_kappa([p for p, _ in pairs], [g for _, g in pairs])


def fmt(interval: Interval) -> str:
    if interval.value is None or interval.low is None or interval.high is None:
        return f"- (n={interval.n})"
    return (
        f"{interval.value:.2f} [{interval.low:.2f}, {interval.high:.2f}]"
        f" (n={interval.n})"
    )


def render_table(
    run_arms: Sequence[Arm],
    scores: dict[str, ArmScores],
    record: dict[str, Any],
    repeats: int,
) -> str:
    base = scores[BASELINE]
    lines = [
        "# Experiment 1: is the Grader right, and does isolating it matter?",
        "",
        f"Split `{record['split']}`, labelled items only. Commit "
        f"`{record['git_commit']}`, dataset sha256 "
        f"`{record['dataset_sha256'][:12]}`, grader prompt "
        f"`{record['prompt_versions']['grader']}`. Each arm ran {repeats} times; "
        "rates are averaged over repeats per item. Intervals are 95% bootstrap "
        "over items (kappa resamples each item with all its repeats); `n` counts "
        "items.",
        "",
        "| Arm | Agreement | Cohen's kappa | False-accept rate | False-reject rate"
        " | Verdict changed | Failed runs | Cost (USD) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for arm in run_arms:
        s = scores[arm.name]
        lines.append(
            f"| {arm.title} | {fmt(bootstrap_interval(s.agreement))}"
            f" | {fmt(bootstrap(s.pairs, _kappa))}"
            f" | {fmt(bootstrap_interval(s.accepted_wrong))}"
            f" | {fmt(bootstrap_interval(s.rejected_right))}"
            f" | {s.flip_rate:.2f} | {s.failures}"
            f" | {record['arms'][arm.name]['cost_usd']:.4f} |"
        )
    lines += [
        "",
        "Paired bootstrap against the shipped Grader on the same items "
        "(arm minus shipped):",
        "",
        "| Arm | Agreement difference | False-accept difference |",
        "|---|---|---|",
    ]
    for arm in run_arms:
        if arm.name == BASELINE:
            continue
        s = scores[arm.name]
        agree = paired_difference(s.agreement, base.agreement)
        false_accept = paired_difference(s.accepted_wrong, base.accepted_wrong)
        lines.append(
            f"| {arm.title} | {fmt(agree.interval)}: {agree.reading}"
            f" | {fmt(false_accept.interval)}: {false_accept.reading} |"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------
def labelled_items(goldens: Path, split: str) -> list[GradingItem]:
    items = [GradingItem.model_validate(row) for row in harness.load_jsonl(goldens)]
    return [i for i in items if i.split == split and i.label is not None]


async def run_experiment(
    model_client: ModelClient,
    settings: Settings,
    *,
    goldens: Path = harness.GOLDENS / "grading.jsonl",
    split: Literal["dev", "test"] = "test",
    repeats: int = 3,
    runs_root: Path = harness.RUNS,
    results_path: Path = harness.RESULTS / "experiment-1.md",
    concurrency: int = 4,
    limit: int | None = None,
) -> Path:
    """Run every arm and save the run. Returns the run directory.

    Raises ``ValueError`` when the split has no labelled items yet.
    """
    items = labelled_items(goldens, split)[:limit]
    if not items:
        raise ValueError(f"No labelled `{split}` items in {goldens} yet")
    order = [i.id for i in items]
    run_dir = harness.new_run_dir(runs_root, EXPERIMENT)
    record: dict[str, Any] = {
        "experiment": EXPERIMENT,
        "split": split,
        "repeats": repeats,
        "limit": limit,
        "git_commit": harness.git_commit(),
        "dataset": str(goldens),
        "dataset_sha256": harness.sha256_of(goldens),
        "prompt_versions": harness.prompt_versions(["grader"]),
        "config": {
            "model_base_url": settings.model_base_url,
            "grader_effort": settings.grader_effort,
            "grader_max_tokens": settings.grader_max_tokens,
            "grader_force_tool": settings.grader_force_tool,
        },
        "arms": {},
    }
    scores: dict[str, ArmScores] = {}
    run_arms = arms(settings)
    # Grading reads and writes no database, so the run opens none.
    for arm in run_arms:
        results = await run_arm(
            model_client, settings, arm, items, repeats, concurrency
        )
        usage: dict[str, int] = {}
        for r in results:
            for key, value in r.usage.items():
                usage[key] = usage.get(key, 0) + value
        record["arms"][arm.name] = {
            "model": arm.spec.model,
            "model_base_url": settings.model_base_url,
            "isolated": arm.isolated,
            "usage": usage,
            "cost_usd": sum(r.cost_usd for r in results),
            "items": [dataclasses.asdict(r) for r in results],
        }
        scores[arm.name] = score(results, order)

    table = render_table(run_arms, scores, record, repeats)
    record["table"] = table
    harness.write_record(run_dir, record)
    harness.write_text(run_dir / "table.md", table)
    if split == "test" and limit is None:
        harness.write_text(results_path, table)
    return run_dir


def main() -> None:
    from app.core.container import build_model_client

    parser = argparse.ArgumentParser(description="Run Experiment 1 (grading).")
    parser.add_argument("--split", choices=["dev", "test"], default="test")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--limit", type=int, default=None, help="smoke runs only")
    args = parser.parse_args()
    settings = Settings()
    try:
        run_dir = asyncio.run(
            run_experiment(
                build_model_client(settings),
                settings,
                split=args.split,
                repeats=args.repeats,
                concurrency=args.concurrency,
                limit=args.limit,
            )
        )
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print((run_dir / "table.md").read_text(encoding="utf-8"))
    print(f"Run saved to {run_dir}")


if __name__ == "__main__":
    main()
