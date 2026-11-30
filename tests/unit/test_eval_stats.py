"""Seam 3: the eval statistics (bootstrap interval, paired bootstrap, kappa)."""

import pytest

from evals.stats import (
    bootstrap_interval,
    cohen_kappa,
    grading_metrics,
    paired_difference,
    verdict_flip_rate,
)


def test_bootstrap_interval_of_constant_scores_is_a_point() -> None:
    interval = bootstrap_interval([1.0] * 20, seed=1)
    assert (interval.value, interval.low, interval.high, interval.n) == (
        1.0,
        1.0,
        1.0,
        20,
    )


def test_bootstrap_interval_brackets_the_mean_with_textbook_width() -> None:
    # 80 items at 50%: the normal approximation gives +-1.96*sqrt(.25/80) = 0.11.
    interval = bootstrap_interval([1.0, 0.0] * 40, seed=7)
    assert interval.value == 0.5
    assert interval.low == pytest.approx(0.39, abs=0.03)
    assert interval.high == pytest.approx(0.61, abs=0.03)


def test_bootstrap_interval_is_reproducible_for_a_seed() -> None:
    scores = [1.0, 0.0, 1.0, 1.0, 0.0, 1.0]
    assert bootstrap_interval(scores, seed=3) == bootstrap_interval(scores, seed=3)


def test_bootstrap_interval_of_nothing_is_undefined() -> None:
    interval = bootstrap_interval([], seed=1)
    assert interval.n == 0
    assert interval.value is None


@pytest.mark.parametrize(
    ("a", "b", "reading"),
    [
        ([1.0] * 40, [0.0] * 40, "better"),
        ([0.0] * 40, [1.0] * 40, "worse"),
        ([1.0, 0.0] * 20, [0.0, 1.0] * 20, "no measurable difference"),
    ],
)
def test_paired_difference_reads_the_interval(
    a: list[float], b: list[float], reading: str
) -> None:
    assert paired_difference(a, b, seed=1).reading == reading


def test_paired_difference_rejects_unpaired_items() -> None:
    with pytest.raises(ValueError, match="same items"):
        paired_difference([1.0], [1.0, 0.0], seed=1)


@pytest.mark.parametrize(
    ("predicted", "gold", "kappa"),
    [
        ([True, False, True, False], [True, False, True, False], 1.0),
        ([False, True, False, True], [True, False, True, False], -1.0),
        # Worked example: po = 0.7, pe = 0.5*0.6 + 0.5*0.4 = 0.5, k = 0.4.
        (
            [True] * 4 + [True] + [False] * 3 + [False, False],
            [True] * 4 + [False] + [False] * 3 + [True, True],
            0.4,
        ),
    ],
)
def test_cohen_kappa(predicted: list[bool], gold: list[bool], kappa: float) -> None:
    assert cohen_kappa(predicted, gold) == pytest.approx(kappa)


def test_cohen_kappa_when_both_raters_say_one_thing_is_one() -> None:
    assert cohen_kappa([True, True], [True, True]) == 1.0


def test_grading_metrics_count_false_accepts_against_wrong_answers() -> None:
    gold = [True, True, False, False, False, False]
    predicted = [True, False, True, False, False, False]
    metrics = grading_metrics(predicted, gold)
    assert metrics.agreement == pytest.approx(4 / 6)
    assert metrics.false_accept_rate == pytest.approx(1 / 4)
    assert metrics.false_reject_rate == pytest.approx(1 / 2)


def test_verdict_flip_rate_is_the_share_of_items_that_changed() -> None:
    repeats = [[True, True, False, True], [True, False, False, True]]
    assert verdict_flip_rate(repeats) == pytest.approx(1 / 4)
