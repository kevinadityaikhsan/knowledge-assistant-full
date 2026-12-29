"""LLM cost in USD from token counts, at the prices the LiteLLM config states for each alias."""

from knowledge_assistant.aliases import ALIASES


def cost_usd(
    purpose: str,
    input_tokens: int,
    output_tokens: int,
    cache_read: int = 0,
    cache_write: int = 0,
    tier: str = "default",
) -> float:
    """`input_tokens` includes the cache reads and writes, and `tier` is the billed service tier."""
    # A Flex alias's call that its fallback answered is billed at the standard price.
    prices = ALIASES[purpose].prices
    price = prices["flex"] if tier == "flex" else prices["default"]
    uncached = max(0, input_tokens - cache_read - cache_write)
    total = (
        uncached * price.input
        + cache_read * price.cached_input
        + cache_write * price.cache_write
        + output_tokens * price.output
    )
    # Small per-call costs are kept unrounded until request or stage totals accumulate.
    return total


def zero_usage() -> dict:
    return {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}


def usage_out(usage: dict) -> dict:
    """A usage total as returned, whose cost adding rounded costs leaves with float error."""
    return {**usage, "cost_usd": round(usage["cost_usd"], 6)}
