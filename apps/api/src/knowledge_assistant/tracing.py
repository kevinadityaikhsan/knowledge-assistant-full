"""MLflow tracing of LangChain and LangGraph runs while a tracking server answers."""

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import httpx
import mlflow
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult
from mlflow.entities import LiveSpan, SpanType
from mlflow.langchain.langchain_tracer import MlflowLangchainTracer
from mlflow.tracing.constant import SpanAttributeKey

from knowledge_assistant.settings import settings
from knowledge_assistant.usage.pricing import PRICES
from knowledge_assistant.usage.tracker import UsageTracker, reply, reply_cost

logger = logging.getLogger(__name__)

RETRY_SECONDS = 15
EXPERIMENT = "knowledge-assistant"

enabled = False


@contextmanager
def decision_trace(payload: dict) -> Iterator[LiveSpan | None]:
    """A span for a decision's answers, usage, cost and errors under the current trace."""
    if not enabled:
        yield None
        return
    with mlflow.start_span(name=f"jev_{payload['model']}", span_type="LLM") as span:
        span.set_attributes({"mlflow.llm.provider": "typesafe", "endpoint": payload["model"]})
        yield span


def slim_span(span: LiveSpan) -> None:
    """Leaves a step its time and errors, as the spans around it hold the content it passes on."""
    if span.parent_id and span.span_type == SpanType.CHAIN:
        span.set_inputs(None)
        span.set_outputs(None)


class PricedTracer(MlflowLangchainTracer):
    """MLflow's LangChain tracer, pricing each model call by its alias as the app bills it."""

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        span = self._get_span_by_run_id(run_id)
        alias = span.get_attribute(SpanAttributeKey.MODEL)
        message = reply(response)
        if alias in PRICES and message is not None:
            input_cost, output_cost = reply_cost(alias, message)
            span.set_attribute(
                SpanAttributeKey.LLM_COST,
                {
                    "input_cost": input_cost,
                    "output_cost": output_cost,
                    "total_cost": input_cost + output_cost,
                },
            )
        super().on_llm_end(response, run_id=run_id, **kwargs)


def callbacks(tracker: UsageTracker) -> list[BaseCallbackHandler]:
    """A model run's handlers: its usage tracker, and the priced tracer while tracing is on."""
    # Autolog adds no tracer of its own to a run that already carries one.
    return [tracker, PricedTracer(run_inline=True)] if enabled else [tracker]


def reachable(uri: str) -> bool:
    try:
        return httpx.get(f"{uri}/health", timeout=2).is_success
    except httpx.HTTPError:
        return False


def connect(uri: str, experiment: str = EXPERIMENT) -> None:
    """Turns tracing on once the tracking server answers, which may be after startup."""
    global enabled
    while True:
        try:
            if reachable(uri):
                mlflow.set_tracking_uri(uri)
                mlflow.set_experiment(experiment)
                # Inline tracing keeps the context, so spans opened inside a runnable nest under it.
                mlflow.langchain.autolog(run_tracer_inline=True)
                mlflow.tracing.configure(span_processors=[slim_span])
                enabled = True
                logger.info("MLflow tracing is on: %s", uri)
                return
        except Exception:
            logger.warning("MLflow tracing initialization failed; retrying", exc_info=True)
        time.sleep(RETRY_SECONDS)


def setup() -> None:
    if not settings.mlflow_tracking_uri:
        logger.info("MLflow tracing is off: no tracking server is configured")
        return
    threading.Thread(
        target=connect, args=(settings.mlflow_tracking_uri,), name="mlflow-tracing", daemon=True
    ).start()


@contextmanager
def chat_trace(question: str, tags: dict[str, str]) -> Iterator[LiveSpan | None]:
    """Wraps one answer in a root span whose input and output judges read as the trace's own."""
    if not enabled:
        yield None
        return
    with mlflow.start_span(name="chat_answer") as span:
        span.set_inputs({"messages": [{"role": "user", "content": question}]})
        mlflow.update_current_trace(tags=tags, session_id=tags["chatroom_id"], user=tags["user_id"])
        yield span


@contextmanager
def follow_up_trace(name: str, chatroom_id: str, message_id: str | None = None) -> Iterator[None]:
    """One named trace for work done for a chat outside its answer, in the chat's session."""
    if not enabled:
        yield
        return
    with mlflow.start_span(name=name):
        tags = {"message_id": message_id} if message_id else None
        mlflow.update_current_trace(tags=tags, session_id=chatroom_id)
        yield


@contextmanager
def tool_trace(name: str, args: object) -> Iterator[LiveSpan | None]:
    """A span for one tool the answer model called, holding its arguments and the reply it read."""
    if not enabled:
        yield None
        return
    with mlflow.start_span(name=name, span_type=SpanType.TOOL) as span:
        span.set_inputs(args)
        yield span


def record_evidence(question: str, sources: list[dict]) -> None:
    """One retriever span per answer, as judges score the answer against each span on its own."""
    if not enabled:
        return
    with mlflow.start_span(name="evidence", span_type=SpanType.RETRIEVER) as span:
        span.set_inputs({"query": question})
        span.set_outputs(sources)


@contextmanager
def memory_trace(user_id: str, source_id: str) -> Iterator[None]:
    if not enabled:
        yield
        return
    with mlflow.start_span(name="personal_memory"):
        mlflow.update_current_trace(tags={"user_id": user_id, "source_message_id": source_id})
        yield


def tag_trace(tags: dict[str, str]) -> None:
    """Adds tags to the trace of the span that is open."""
    if enabled:
        mlflow.update_current_trace(tags=tags)


@contextmanager
def document_trace(document_id: str) -> Iterator[None]:
    """Groups the LLM calls of one indexing run into one trace."""
    if not enabled:
        yield
        return
    with mlflow.start_span(name="index_document"):
        mlflow.update_current_trace(tags={"document_id": document_id})
        yield
