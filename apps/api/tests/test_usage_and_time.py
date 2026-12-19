import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from knowledge_assistant.clients.llm import ALIASES, FLEX_TIMEOUTS, chat_model
from knowledge_assistant.decisions import TASKS
from knowledge_assistant.metrics import LLM_COST
from knowledge_assistant.shared.time import iso, jakarta_day_start, jakarta_next_midnight
from knowledge_assistant.tables.specify import SPEC_TIMEOUT
from knowledge_assistant.usage.pricing import PRICES, cost_usd
from knowledge_assistant.usage.tracker import UsageTracker


@pytest.mark.parametrize("alias", ["extract", "suggest"])
def test_cost_uses_the_price_of_the_model_behind_the_alias(alias: str) -> None:
    assert cost_usd(alias, 1_000_000, 0) == 1.00
    assert cost_usd(alias, 0, 1_000_000) == 5.00
    assert cost_usd(alias, 1_000_000, 0, cache_read=1_000_000) == 0.05
    assert cost_usd(alias, 1_000_000, 0, cache_write=1_000_000) == 1.25
    assert cost_usd("ocr", 1_000_000, 1_000_000) == 0.60
    assert cost_usd("ocr", 907, 130) == pytest.approx(0.0001557)


def test_cost_prices_cache_reads_and_writes() -> None:
    # Values reported for one long prompt sent twice: the first call writes the cache.
    assert cost_usd("extract", 1806, 18, cache_write=1803) == pytest.approx(0.00234675)
    assert cost_usd("extract", 1806, 18, cache_read=1803) == pytest.approx(0.00018315)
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


def test_every_returned_usage_total_rounds_away_the_error_of_adding_costs() -> None:
    from bson import ObjectId

    from knowledge_assistant.chatrooms.views import chatroom_out, message_out
    from knowledge_assistant.documents.views import document_out

    # Adding stored costs in MongoDB leaves float error, as here.
    usage = {"input_tokens": 3, "output_tokens": 1, "cost_usd": 0.1 + 0.2}
    when, actor = datetime(2026, 12, 13, tzinfo=UTC), {"user_id": ObjectId(), "name": "Admin"}
    room = {"_id": ObjectId(), "title": "Room", "space_ids": [], "usage": usage}
    room |= {"created_at": when, "updated_at": when, "last_message_at": when}
    message = {"_id": ObjectId(), "chatroom_id": room["_id"], "role": "assistant", "usage": usage}
    message |= {"content": "Answer.", "created_at": when, "status": "completed", "space_ids": []}
    message |= {"language": "en", "citations": [], "latency": {}, "feedback": None}
    processing = dict.fromkeys(("stage", "progress", "queued_at", "started_at", "finished_at"))
    processing |= {"attempts": 1, "duration_ms": 1, "error": None, "stages": []}
    document = {"_id": ObjectId(), "space_id": "s", "filename": "a.pdf", "source_format": "pdf"}
    document |= {"size_bytes": 1, "page_count": 1, "summary": "", "knowledge": {}, "usage": usage}
    document |= {"status": "indexed", "status_history": [], "uploaded_by": actor}
    document |= {"uploaded_at": when, "reviewed_by": None, "reviewed_at": None, "review_note": None}
    document |= {"replaced_by": None, "replaced_at": None, "processing": processing}
    shown = [
        chatroom_out(room)["usage"],
        message_out(message, {})["usage"],
        document_out(document, {"_id": ObjectId(), "role": "admin"}, [], None)["usage"],
    ]
    assert shown == [{"input_tokens": 3, "output_tokens": 1, "cost_usd": 0.3}] * 3


async def test_a_flex_call_costs_half_and_its_tier_named_cache_reads_count() -> None:
    def result(tier: str, details: dict) -> LLMResult:
        usage = {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100}
        message = AIMessage(
            content="ok",
            usage_metadata={**usage, "input_token_details": details},
            response_metadata={"service_tier": tier},
        )
        return LLMResult(generations=[[ChatGeneration(message=message)]])

    costs = []
    for tier, details in [("default", {"cache_read": 800}), ("flex", {"flex_cache_read": 800})]:
        tracker, run = UsageTracker(), uuid4()
        await tracker.on_chat_model_start({}, [], run_id=run, metadata={"ls_model_name": "extract"})
        await tracker.on_llm_end(result(tier, details), run_id=run)
        costs.append(tracker.cost)
    assert costs == [pytest.approx(cost_usd("extract", 1000, 100, cache_read=800)), costs[0] / 2]


def test_background_aliases_use_flex_and_fall_back_to_their_standard_twin() -> None:
    config = yaml.safe_load(
        (Path(__file__).parents[3] / "infra/litellm/config.yaml").read_text(encoding="utf-8")
    )
    deployments: dict[str, list[dict]] = {}
    for entry in config["model_list"]:
        deployments.setdefault(entry["model_name"], []).append(entry["litellm_params"])
    flex = {name for name, found in deployments.items() if found[0].get("service_tier") == "flex"}
    # The judge alias serves MLflow, which calls LiteLLM without the app's client.
    assert flex == set(FLEX_TIMEOUTS) | {"judge"}
    fallbacks = {k: v for item in config["router_settings"]["fallbacks"] for k, v in item.items()}
    assert set(fallbacks) == flex
    for alias in flex:
        [chosen], [twin] = deployments[alias], deployments[f"{alias}-standard"]
        assert chosen["service_tier"] == "flex"
        assert alias not in FLEX_TIMEOUTS or chosen["timeout"] == FLEX_TIMEOUTS[alias]
        assert fallbacks[alias] == [f"{alias}-standard"] and "service_tier" not in twin
        same = ("model", "reasoning_effort", "temperature")
        assert [chosen.get(k) for k in same] == [twin.get(k) for k in same]


def test_transcription_runs_at_temperature_0_and_temperature_runs_without_reasoning() -> None:
    config = yaml.safe_load(
        (Path(__file__).parents[3] / "infra/litellm/config.yaml").read_text(encoding="utf-8")
    )
    deployments = {entry["model_name"]: entry["litellm_params"] for entry in config["model_list"]}
    assert deployments["ocr"]["temperature"] == deployments["ocr-standard"]["temperature"] == 0
    for params in deployments.values():
        if "temperature" in params:
            assert params["reasoning_effort"] == "none"


def test_openai_stores_no_response_as_storing_holds_the_end_of_a_stream() -> None:
    config = yaml.safe_load(
        (Path(__file__).parents[3] / "infra/litellm/config.yaml").read_text(encoding="utf-8")
    )
    served = [entry["litellm_params"] for entry in config["model_list"]]
    openai = [params for params in served if params["model"].startswith("openai/")]
    assert openai and all(params.get("store") is False for params in openai)


def test_a_flex_alias_waits_out_its_flex_attempt_before_the_standard_timeout() -> None:
    assert chat_model("extract", timeout=600).request_timeout == 600 + FLEX_TIMEOUTS["extract"]
    assert chat_model("chat").request_timeout == 120


def test_a_worksheet_reading_waits_for_both_tiers_as_litellm_sets_them() -> None:
    config = yaml.safe_load(
        (Path(__file__).parents[3] / "infra/litellm/config.yaml").read_text(encoding="utf-8")
    )
    deployments = {entry["model_name"]: entry["litellm_params"] for entry in config["model_list"]}
    assert deployments["specify-standard"]["timeout"] == SPEC_TIMEOUT
    waited = chat_model("specify", timeout=SPEC_TIMEOUT).request_timeout
    assert waited == deployments["specify"]["timeout"] + SPEC_TIMEOUT
