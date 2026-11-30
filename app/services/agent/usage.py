"""Per-request usage, timings and cost from the price table."""

from dataclasses import dataclass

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
