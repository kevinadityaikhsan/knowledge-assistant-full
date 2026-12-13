"""Tracing turns on once the server answers, and model-call spans carry the billed cost."""

import ast
from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from mlflow.langchain.langchain_tracer import MlflowLangchainTracer
from mlflow.tracing.constant import SpanAttributeKey

from knowledge_assistant import tracing
from knowledge_assistant.tracing import PricedTracer, slim_span
from knowledge_assistant.usage.pricing import cost_usd
from knowledge_assistant.usage.tracker import UsageTracker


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
    monkeypatch.setattr(tracing, "reachable", lambda _: next(answers))
    monkeypatch.setattr(tracing.time, "sleep", sleeps.append)
    monkeypatch.setattr(tracing, "mlflow", mlflow)
    monkeypatch.setattr(tracing, "enabled", False)
    tracing.connect("http://mlflow:5000")
    assert tracing.enabled and sleeps == [tracing.RETRY_SECONDS] * 3
    assert mlflow.set_experiment.call_count == 2
    mlflow.langchain.autolog.assert_called_once_with(run_tracer_inline=True)
    mlflow.tracing.configure.assert_called_once_with(span_processors=[slim_span])


def answered(tier: str, details: dict) -> LLMResult:
    usage = {"input_tokens": 6000, "output_tokens": 400, "total_tokens": 6400}
    message = AIMessage(
        content="ok",
        usage_metadata={**usage, "input_token_details": details},
        response_metadata={"service_tier": tier},
    )
    return LLMResult(generations=[[ChatGeneration(message=message)]])


def traced(monkeypatch: pytest.MonkeyPatch, span: Span, response: LLMResult) -> None:
    """Ends a model run through the priced tracer, which hands the run on to MLflow's tracer."""
    ended: list[UUID] = []
    monkeypatch.setattr(PricedTracer, "_get_span_by_run_id", lambda self, run_id: span)
    monkeypatch.setattr(
        MlflowLangchainTracer, "on_llm_end", lambda self, _, run_id, **__: ended.append(run_id)
    )
    run = uuid4()
    PricedTracer().on_llm_end(response, run_id=run)
    assert ended == [run]


def test_a_call_is_priced_at_the_tier_that_answered_it_with_its_cached_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    costs = []
    # A Flex alias's fallback reports the default tier, and LangChain names Flex cache counts.
    for tier, details in [("default", {"cache_read": 1000}), ("flex", {"flex_cache_read": 1000})]:
        span = Span(**{SpanAttributeKey.MODEL: "extract"})
        traced(monkeypatch, span, answered(tier, details))
        costs.append(span.attributes[SpanAttributeKey.LLM_COST])
    standard, flex = costs
    assert standard["total_cost"] == standard["input_cost"] + standard["output_cost"]
    assert standard["total_cost"] == pytest.approx(cost_usd("extract", 6000, 400, cache_read=1000))
    assert standard["output_cost"] == pytest.approx(400 * 5.00 / 1_000_000)
    assert flex == pytest.approx({key: value / 2 for key, value in standard.items()})


def test_spans_without_an_alias_or_usage_are_left_to_mlflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for span, response in (
        (Span(**{SpanAttributeKey.MODEL: "jev-1.14.0"}), answered("default", {})),
        (Span(**{SpanAttributeKey.MODEL: "chat"}), LLMResult(generations=[[]])),
        (Span(), answered("default", {})),
    ):
        traced(monkeypatch, span, response)
        assert SpanAttributeKey.LLM_COST not in span.attributes


def test_a_model_run_carries_the_priced_tracer_only_while_tracing_is_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker = UsageTracker()
    monkeypatch.setattr(tracing, "enabled", False)
    assert tracing.callbacks(tracker) == [tracker]
    monkeypatch.setattr(tracing, "enabled", True)
    found, tracer = tracing.callbacks(tracker)
    assert found is tracker and isinstance(tracer, PricedTracer) and tracer.run_inline


def test_every_model_run_takes_its_handlers_from_the_tracing_helper() -> None:
    package = Path(tracing.__file__).parent
    offenders = [
        f"{path.relative_to(package).as_posix()}:{node.lineno}"
        for path in package.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values, strict=True)
        if isinstance(key, ast.Constant) and key.value == "callbacks"
        if not (isinstance(value, ast.Call) and ast.unparse(value.func) == "tracing.callbacks")
    ]
    assert offenders == []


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
