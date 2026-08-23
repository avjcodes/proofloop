"""Model pricing table used for estimated cost. One entry per model ID, with a review date."""

from __future__ import annotations

from typing import NamedTuple

# Prices are USD per million tokens, taken from the published Anthropic pricing page.
# Pricing changes. Anything derived from this table is an estimate, never billing data.
PRICING_REVIEWED = "2026-08-23"


class ModelPrice(NamedTuple):
    input_usd_per_mtok: float
    output_usd_per_mtok: float


# Claude Sonnet 5 has promotional introductory pricing that ends 2026-08-31. The standard
# rate is listed here on purpose, so the estimate never reads lower than the real bill.
PRICES: dict[str, ModelPrice] = {
    "claude-opus-5": ModelPrice(5.00, 25.00),
    "claude-sonnet-5": ModelPrice(3.00, 15.00),
    "claude-haiku-4-5": ModelPrice(1.00, 5.00),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """Estimated USD for the given token counts, or None when the model has no entry.

    Returning None is deliberate. A missing price is reported as unknown rather than
    guessed, so nothing downstream can quietly assume a rate.
    """
    price = PRICES.get(model)
    if price is None:
        return None
    return (
        input_tokens * price.input_usd_per_mtok + output_tokens * price.output_usd_per_mtok
    ) / 1_000_000
