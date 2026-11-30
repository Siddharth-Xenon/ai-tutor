"""Summing counters, such as a model request's token usage."""

from collections.abc import Mapping


def add_counts(*counts: Mapping[str, int]) -> dict[str, int]:
    """Sum ``counts`` key by key; a key missing from one counts as 0. Keys
    come out sorted, so the result reads the same whatever order they came."""
    keys = sorted({key for count in counts for key in count})
    return {key: sum(count.get(key, 0) for count in counts) for key in keys}
