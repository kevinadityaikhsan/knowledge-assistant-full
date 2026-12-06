"""Tracing turns on once the server answers, and model-call spans carry the billed cost."""

from unittest.mock import MagicMock

import pytest
from mlflow.tracing.constant import SpanAttributeKey

from knowledge_assistant import tracing
from knowledge_assistant.tracing import price_span, slim_span
from knowledge_assistant.usage.pricing import cost_usd


class Span:
    def __init__(self, **attributes: object) -> None:
        self.attributes = attributes

    def get_attribute(self, key: str) -> object:
        return self.attributes.get(key)

    def set_attribute(self, key: str, value: object) -> None:
        self.attributes[key] = value


def test_tracing_waits_for_a_tracking_server_that_starts_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter([False, False, True, True])
    sleeps: list[float] = []
    mlflow = MagicMock()
    mlflow.set_experiment.side_effect = [RuntimeError("Server unavailable"), None]
    monkeypatch.setattr(tracing, "_reachable", lambda _: next(answers))
    monkeypatch.setattr(tracing.time, "sleep", sleeps.append)
    monkeypatch.setattr(tracing, "mlflow", mlflow)
    monkeypatch.setattr(tracing, "enabled", False)
    tracing.connect("http://mlflow:5000")
    assert tracing.enabled and sleeps == [tracing.RETRY_SECONDS] * 3
    assert mlflow.set_experiment.call_count == 2
    mlflow.langchain.autolog.assert_called_once_with(run_tracer_inline=True)
    mlflow.tracing.configure.assert_called_once_with(span_processors=[price_span, slim_span])


def test_an_alias_call_is_priced_with_its_cached_tokens() -> None:
    usage = {"input_tokens": 6000, "output_tokens": 400, "cache_read_input_tokens": 1000}
    span = Span(**{SpanAttributeKey.MODEL: "chat", SpanAttributeKey.CHAT_USAGE: usage})
    price_span(span)
    cost = span.attributes[SpanAttributeKey.LLM_COST]
    assert cost["total_cost"] == cost["input_cost"] + cost["output_cost"]
    assert abs(cost["total_cost"] - cost_usd("chat", 6000, 400, cache_read=1000)) < 1e-12
    assert abs(cost["output_cost"] - 400 * 0.50 / 1_000_000) < 1e-12


def test_spans_without_an_alias_or_usage_are_left_to_mlflow() -> None:
    usage = {"input_tokens": 800, "output_tokens": 0}
    for span in (
        Span(**{SpanAttributeKey.MODEL: "jev-1.14.0", SpanAttributeKey.CHAT_USAGE: usage}),
        Span(**{SpanAttributeKey.MODEL: "chat"}),
        Span(),
    ):
        price_span(span)
        assert SpanAttributeKey.LLM_COST not in span.attributes


def test_an_answer_leaves_one_retriever_span_with_every_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mlflow = MagicMock()
    monkeypatch.setattr(tracing, "mlflow", mlflow)
    monkeypatch.setattr(tracing, "enabled", True)
    sources = [{"text": "A passage"}, {"text": "Result: 16.1", "queried": True}]
    tracing.record_evidence("Which council?", sources)
    mlflow.start_span.assert_called_once_with(name="evidence", span_type="RETRIEVER")
    span = mlflow.start_span.return_value.__enter__.return_value
    span.set_outputs.assert_called_once_with(sources)


def test_work_after_an_answer_is_one_named_trace_in_the_chat_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mlflow = MagicMock()
    monkeypatch.setattr(tracing, "mlflow", mlflow)
    monkeypatch.setattr(tracing, "enabled", True)
    with tracing.follow_up_trace("answer_proof", "room-1", "message-1"):
        mlflow.start_span.assert_called_once_with(name="answer_proof")
    mlflow.update_current_trace.assert_called_once_with(
        tags={"message_id": "message-1"}, session_id="room-1"
    )


def test_a_tool_call_is_one_span_with_its_arguments_and_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mlflow = MagicMock()
    monkeypatch.setattr(tracing, "mlflow", mlflow)
    monkeypatch.setattr(tracing, "enabled", True)
    with tracing.tool_trace("RunSql", {"sql": "SELECT 1"}) as span:
        span.set_outputs("1 row")
    mlflow.start_span.assert_called_once_with(name="RunSql", span_type="TOOL")
    span.set_inputs.assert_called_once_with({"sql": "SELECT 1"})
