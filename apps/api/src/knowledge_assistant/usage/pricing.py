"""LLM cost estimates in USD from token counts, priced per LiteLLM alias and System One task."""

from typing import NamedTuple


class Price(NamedTuple):
    """USD per 1M tokens."""

    input: float
    cached_input: float
    cache_write: float
    output: float


GPT_6_1_TERRA = Price(input=1.00, cached_input=0.05, cache_write=1.25, output=5.00)
GPT_6_LUNA = Price(input=0.10, cached_input=0.01, cache_write=0.125, output=0.50)
JEV_1_14 = Price(input=0.042, cached_input=0.042, cache_write=0.042, output=0.00)

# OpenAI bills the Flex tier at half of every standard price.
TIER_SHARES = {"flex": 0.5}

# The model behind each alias in infra/litellm/config.yaml, with Jev for System One tasks.
PRICES: dict[str, Price] = {
    "chat": GPT_6_LUNA,
    "analyze": GPT_6_LUNA,
    "ocr": GPT_6_LUNA,
    "split": GPT_6_LUNA,
    "extract": GPT_6_1_TERRA,
    "decide": JEV_1_14,
    "decide_indexing": JEV_1_14,
    "suggest": GPT_6_1_TERRA,
    "review": GPT_6_LUNA,
    "coverage": GPT_6_LUNA,
    "specify": GPT_6_LUNA,
    "summarize": GPT_6_LUNA,
    "title": GPT_6_LUNA,
    "memory": GPT_6_LUNA,
}


def cost_usd(
    purpose: str,
    input_tokens: int,
    output_tokens: int,
    cache_read: int = 0,
    cache_write: int = 0,
    tier: str = "default",
) -> float:
    """`input_tokens` includes the cache reads and writes, and `tier` is the billed service tier."""
    price = PRICES[purpose]
    uncached = max(0, input_tokens - cache_read - cache_write)
    total = (
        uncached * price.input
        + cache_read * price.cached_input
        + cache_write * price.cache_write
        + output_tokens * price.output
    )
    # Small per-call costs are kept unrounded until request or stage totals accumulate.
    return total * TIER_SHARES.get(tier, 1.0) / 1_000_000


def zero_usage() -> dict:
    return {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}


def usage_out(usage: dict) -> dict:
    """A usage total as returned, whose cost adding rounded costs leaves with float error."""
    return {**usage, "cost_usd": round(usage["cost_usd"], 6)}
