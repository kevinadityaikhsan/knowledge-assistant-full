import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from knowledge_assistant.clients.decisions import TASKS
from knowledge_assistant.clients.llm import ALIASES
from knowledge_assistant.metrics import LLM_COST
from knowledge_assistant.shared.time import iso, jakarta_day_start, jakarta_next_midnight
from knowledge_assistant.usage.pricing import PRICES, cost_usd


@pytest.mark.parametrize("alias", ["chat", "extract", "suggest"])
def test_cost_uses_the_price_of_the_model_behind_the_alias(alias: str) -> None:
    assert cost_usd(alias, 1_000_000, 0) == 1.00
    assert cost_usd(alias, 0, 1_000_000) == 5.00
    assert cost_usd(alias, 1_000_000, 0, cache_read=1_000_000) == 0.05
    assert cost_usd(alias, 1_000_000, 0, cache_write=1_000_000) == 1.25
    assert cost_usd("ocr", 1_000_000, 1_000_000) == 0.60
    assert cost_usd("ocr", 907, 130) == pytest.approx(0.0001557)


def test_cost_prices_cache_reads_and_writes() -> None:
    # Values reported for one long prompt sent twice: the first call writes the cache.
    assert cost_usd("chat", 1806, 18, cache_write=1803) == pytest.approx(0.00234675)
    assert cost_usd("chat", 1806, 18, cache_read=1803) == pytest.approx(0.00018315)
    assert cost_usd("decide", 1, 10) == pytest.approx(0.042 / 1_000_000)


def test_jakarta_day_starts_at_17_00_utc() -> None:
    at = datetime(2026, 10, 9, 18, 30, tzinfo=UTC)
    assert iso(jakarta_day_start(at)) == "2026-10-09T17:00:00.000Z"
    assert iso(jakarta_next_midnight(at)) == "2026-10-10T17:00:00.000Z"


def test_timestamp_text_sorts_like_time_within_a_second() -> None:
    whole = datetime(2026, 1, 1, tzinfo=UTC)
    later = whole.replace(microsecond=999_000)
    assert iso(whole) < iso(later) == "2026-01-01T00:00:00.999Z"


def test_every_model_alias_has_a_price_and_metric_labels() -> None:
    config = (Path(__file__).parents[3] / "infra/litellm/config.yaml").read_text(encoding="utf-8")
    # The judge alias serves evaluation and MLflow, which price their own calls.
    aliases = set(re.findall(r"model_name: (\w+)", config)) - {"judge"}
    assert aliases == set(PRICES) == {*ALIASES, *TASKS}
    labelled = {
        sample.labels["purpose"] for metric in LLM_COST.collect() for sample in metric.samples
    }
    assert set(PRICES) <= labelled


def test_a_cache_read_beyond_the_input_never_makes_a_negative_cost() -> None:
    assert cost_usd("chat", 10, 0, cache_read=100) >= 0
