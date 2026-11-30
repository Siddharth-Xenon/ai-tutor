"""Eval statistics shared by every experiment (pure).

Every number is reported with its sample size and a 95% percentile bootstrap
interval. Alternatives are compared on the same items with a paired bootstrap
of the per-item difference; an interval that contains zero reads "no
measurable difference".
"""

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass

RESAMPLES = 10_000
NO_DIFFERENCE = "no measurable difference"


@dataclass(frozen=True, slots=True)
class Interval:
    """A mean over ``n`` items with its 95% bootstrap interval.

    ``value`` is ``None`` when there are no items.
    """

    value: float | None
    low: float | None
    high: float | None
    n: int


@dataclass(frozen=True, slots=True)
class Difference:
    """Arm A minus arm B on the same items, and how to read it."""

    interval: Interval
    reading: str


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def bootstrap[T](
    items: Sequence[T],
    statistic: Callable[[Sequence[T]], float],
    *,
    seed: int = 0,
    resamples: int = RESAMPLES,
) -> Interval:
    """Percentile bootstrap of ``statistic`` over items resampled with
    replacement (used for kappa, which is not a mean of per-item scores)."""
    n = len(items)
    if n == 0:
        return Interval(None, None, None, 0)
    rng = random.Random(seed)
    stats = sorted(statistic(rng.choices(items, k=n)) for _ in range(resamples))
    low = stats[int(0.025 * (resamples - 1))]
    high = stats[int(0.975 * (resamples - 1))]
    return Interval(statistic(items), low, high, n)


def bootstrap_interval(
    scores: Sequence[float], *, seed: int = 0, resamples: int = RESAMPLES
) -> Interval:
    """Percentile bootstrap of the mean of per-item ``scores``."""
    return bootstrap(scores, _mean, seed=seed, resamples=resamples)


def paired_difference(
    a: Sequence[float],
    b: Sequence[float],
    *,
    seed: int = 0,
    resamples: int = RESAMPLES,
) -> Difference:
    """Paired bootstrap of ``a - b``; both lists score the same items in order."""
    if len(a) != len(b):
        raise ValueError("A paired comparison needs scores on the same items")
    diffs = [x - y for x, y in zip(a, b, strict=True)]
    interval = bootstrap_interval(diffs, seed=seed, resamples=resamples)
    if interval.low is None or interval.high is None:
        return Difference(interval, NO_DIFFERENCE)
    if interval.low > 0:
        reading = "better"
    elif interval.high < 0:
        reading = "worse"
    else:
        reading = NO_DIFFERENCE
    return Difference(interval, reading)


def cohen_kappa(predicted: Sequence[bool], gold: Sequence[bool]) -> float:
    """Agreement beyond chance between two binary raters.

    When chance agreement is total (both raters give one answer to every item)
    kappa is undefined; it is 1.0 if they agree and 0.0 otherwise.
    """
    n = len(gold)
    if n == 0 or len(predicted) != n:
        raise ValueError("kappa needs two non-empty ratings of the same items")
    observed = sum(p == g for p, g in zip(predicted, gold, strict=True)) / n
    p_yes = sum(predicted) / n
    g_yes = sum(gold) / n
    chance = p_yes * g_yes + (1 - p_yes) * (1 - g_yes)
    if chance == 1.0:
        return 1.0 if observed == 1.0 else 0.0
    return (observed - chance) / (1 - chance)


@dataclass(frozen=True, slots=True)
class GradingMetrics:
    """Rates are ``None`` when their denominator is empty."""

    agreement: float
    kappa: float
    false_accept_rate: float | None
    """Wrong answers graded correct, over all wrong answers (the costly error)."""
    false_reject_rate: float | None
    """Right answers graded wrong, over all right answers."""
    n: int


def grading_metrics(predicted: Sequence[bool], gold: Sequence[bool]) -> GradingMetrics:
    pairs = list(zip(predicted, gold, strict=True))
    wrong = [p for p, g in pairs if not g]
    right = [p for p, g in pairs if g]
    return GradingMetrics(
        agreement=sum(p == g for p, g in pairs) / len(pairs),
        kappa=cohen_kappa(predicted, gold),
        false_accept_rate=sum(wrong) / len(wrong) if wrong else None,
        false_reject_rate=sum(not p for p in right) / len(right) if right else None,
        n=len(pairs),
    )


def verdict_flip_rate(repeats: Sequence[Sequence[bool]]) -> float:
    """Share of items whose verdict was not the same in every repeat."""
    items = list(zip(*repeats, strict=True))
    if not items:
        return 0.0
    return sum(len(set(verdicts)) > 1 for verdicts in items) / len(items)
