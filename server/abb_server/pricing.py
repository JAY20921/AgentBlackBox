"""Cost estimates per model, in USD per 1M tokens.

Treat these as **estimates**: provider prices change, so edit this table to match your
contracts. Lookup uses the longest matching prefix of the lowercased model name. Known local
runtimes cost $0. Unknown models have no cost (``None``).
"""

from __future__ import annotations

from typing import NamedTuple


class Price(NamedTuple):
    input_per_m: float
    output_per_m: float


PRICES: dict[str, Price] = {
    # OpenAI
    "gpt-4o-mini": Price(0.15, 0.60),
    "gpt-4o": Price(2.50, 10.00),
    "gpt-4.1-nano": Price(0.10, 0.40),
    "gpt-4.1-mini": Price(0.40, 1.60),
    "gpt-4.1": Price(2.00, 8.00),
    "o4-mini": Price(1.10, 4.40),
    "o3": Price(2.00, 8.00),
    # Anthropic
    "claude-3-5-haiku": Price(0.80, 4.00),
    "claude-haiku-4": Price(1.00, 5.00),
    "claude-3-5-sonnet": Price(3.00, 15.00),
    "claude-3-7-sonnet": Price(3.00, 15.00),
    "claude-sonnet-4": Price(3.00, 15.00),
    "claude-opus-4": Price(15.00, 75.00),
}

# Local / self-hosted model families: free to run.
FREE_PREFIXES: tuple[str, ...] = (
    "qwen",
    "llama",
    "mistral",
    "mixtral",
    "gemma",
    "phi",
    "deepseek",
    "ollama/",
    "scripted",
    "fake",
)


def price_for(model: str | None) -> Price | None:
    if not model:
        return None
    name = model.lower()
    if name.startswith(FREE_PREFIXES):
        return Price(0.0, 0.0)
    best: str | None = None
    for prefix in PRICES:
        if name.startswith(prefix) and (best is None or len(prefix) > len(best)):
            best = prefix
    return PRICES[best] if best else None


def estimate_cost(
    model: str | None, input_tokens: int | None, output_tokens: int | None
) -> float | None:
    """Estimated USD cost of one call, or None if the model is unknown or there are no tokens."""
    if input_tokens is None and output_tokens is None:
        return None
    price = price_for(model)
    if price is None:
        return None
    return (
        (input_tokens or 0) * price.input_per_m + (output_tokens or 0) * price.output_per_m
    ) / 1e6
