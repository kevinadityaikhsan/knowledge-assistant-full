"""LLM cost in USD from token counts, priced per LiteLLM alias."""

from typing import NamedTuple


class Price(NamedTuple):
    """USD per 1M tokens."""

    input: float
    cached_input: float
    cache_write: float
    output: float


GPT_6_1_SOL = Price(input=2.00, cached_input=0.10, cache_write=2.50, output=10.00)
GPT_6_LUNA = Price(input=0.10, cached_input=0.01, cache_write=0.125, output=0.50)

# The model behind each alias in infra/litellm/config.yaml.
PRICES: dict[str, Price] = {
    "chat": GPT_6_1_SOL,
    "analyze": GPT_6_LUNA,
    "ocr": GPT_6_LUNA,
    "extract": GPT_6_1_SOL,
    "merge": GPT_6_LUNA,
    "suggest": GPT_6_1_SOL,
    "review": GPT_6_LUNA,
    "coverage": GPT_6_LUNA,
    "summarize": GPT_6_LUNA,
    "title": GPT_6_LUNA,
}


def cost_usd(
    purpose: str,
    input_tokens: int,
    output_tokens: int,
    cache_read: int = 0,
    cache_write: int = 0,
) -> float:
    """`input_tokens` includes the cache reads and writes, as the provider reports it."""
    price = PRICES[purpose]
    uncached = input_tokens - cache_read - cache_write
    total = (
        uncached * price.input
        + cache_read * price.cached_input
        + cache_write * price.cache_write
        + output_tokens * price.output
    )
    return round(total / 1_000_000, 6)


def zero_usage() -> dict:
    return {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
