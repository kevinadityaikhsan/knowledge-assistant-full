from datetime import UTC, datetime

import pytest

from knowledge_assistant.shared.time import iso, jakarta_day_start, jakarta_next_midnight
from knowledge_assistant.usage.pricing import cost_usd


def test_cost_uses_the_price_of_the_model_behind_the_alias() -> None:
    assert cost_usd("chat", 1_000_000, 0) == 2.00
    assert cost_usd("ocr", 1_000_000, 1_000_000) == 0.60
    assert cost_usd("ocr", 907, 130) == 0.000156


def test_cost_prices_cache_reads_and_writes() -> None:
    # Values reported for one long prompt sent twice: the first call writes the cache.
    assert cost_usd("chat", 1806, 18, cache_write=1803) == pytest.approx(0.0046935, abs=1e-6)
    assert cost_usd("chat", 1806, 18, cache_read=1803) == 0.000366


def test_jakarta_day_starts_at_17_00_utc() -> None:
    at = datetime(2026, 10, 9, 18, 30, tzinfo=UTC)
    assert iso(jakarta_day_start(at)) == "2026-10-09T17:00:00Z"
    assert iso(jakarta_next_midnight(at)) == "2026-10-10T17:00:00Z"
