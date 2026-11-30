"""Per-request usage, timings and cost from the price table."""

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any

from app.core.config import ModelPrice

_PER_MILLION = 1_000_000


@dataclass(frozen=True, slots=True)
class RequestMetadata:
    """Facts about one model request, stored beside its content blocks.

    ``time_to_first_token_ms`` runs to the first event the ``ModelClient``
    yields, which is the first visible text: thinking time is included, so it
    measures how long the User waits to see the reply start.
    """

    model: str
    usage: dict[str, int]
    stop_reason: str | None
    time_to_first_token_ms: int
    total_ms: int
    cost_usd: float | None


def cost_usd(usage: dict[str, int], price: ModelPrice | None) -> float | None:
    """Cost of one request, or ``None`` when the model has no configured price.

    ``input_tokens`` excludes cached tokens: the API reports cache reads and
    writes separately, so the four buckets are priced independently.
    """
    if price is None:
        return None
    total = (
        usage.get("input_tokens", 0) * price.input
        + usage.get("output_tokens", 0) * price.output
        + usage.get("cache_read_input_tokens", 0) * price.cache_read
        + usage.get("cache_creation_input_tokens", 0) * price.cache_write
    )
    return total / _PER_MILLION


USAGE_KEYS = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "output_tokens",
)


@dataclass(frozen=True, slots=True)
class UsageTotals:
    """Sums over several requests, as the Trace shows them.

    ``time_to_first_token_ms`` is the first request's: how long until anything
    appeared. ``total_ms`` is model time, summed over requests; tool time
    between requests is not in it. ``cost_usd`` is ``None`` only when no
    request had a price.
    """

    input_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int
    output_tokens: int
    time_to_first_token_ms: int
    total_ms: int
    cost_usd: float | None
    requests: int


def totals(requests: Sequence[RequestMetadata]) -> UsageTotals:
    costs = [r.cost_usd for r in requests if r.cost_usd is not None]
    sums = {k: sum(r.usage.get(k, 0) for r in requests) for k in USAGE_KEYS}
    return UsageTotals(
        **sums,
        time_to_first_token_ms=requests[0].time_to_first_token_ms if requests else 0,
        total_ms=sum(r.total_ms for r in requests),
        cost_usd=sum(costs) if costs else None,
        requests=len(requests),
    )


def to_json(metadata: RequestMetadata) -> dict[str, Any]:
    return asdict(metadata)


def from_json(data: dict[str, Any]) -> RequestMetadata:
    return RequestMetadata(
        model=data["model"],
        usage=dict(data.get("usage") or {}),
        stop_reason=data.get("stop_reason"),
        time_to_first_token_ms=int(data.get("time_to_first_token_ms") or 0),
        total_ms=int(data.get("total_ms") or 0),
        cost_usd=data.get("cost_usd"),
    )
