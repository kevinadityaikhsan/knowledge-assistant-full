"""MLflow tracing of LangChain and LangGraph runs, on while a tracking server is configured and
once it answers."""

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import mlflow
from mlflow.entities import LiveSpan, SpanType
from mlflow.tracing.constant import SpanAttributeKey

from knowledge_assistant.settings import settings
from knowledge_assistant.usage.pricing import PRICES, cost_usd

logger = logging.getLogger(__name__)

RETRY_SECONDS = 15

enabled = False


@contextmanager
def decision_trace(payload: dict) -> Iterator[LiveSpan | None]:
    """Record decision inputs, distributions, usage, and errors under the current trace."""
    if not enabled:
        yield None
        return
    with mlflow.start_span(name=f"jev_{payload['model']}", span_type="LLM") as span:
        span.set_inputs({"state": payload["state"], "questions": payload["questions"]})
        span.set_attributes({"mlflow.llm.provider": "typesafe", "endpoint": payload["model"]})
        yield span


def price_span(span: LiveSpan) -> None:
    """Prices a model call by its alias, as the app bills it. MLflow keeps a cost a span carries
    and sums it into the trace; it can't price an alias name itself."""
    alias = span.get_attribute(SpanAttributeKey.MODEL)
    usage = span.get_attribute(SpanAttributeKey.CHAT_USAGE)
    if alias not in PRICES or not usage:
        return
    cached = usage.get("cache_read_input_tokens") or 0
    written = usage.get("cache_creation_input_tokens") or 0
    input_cost = cost_usd(alias, usage.get("input_tokens") or 0, 0, cached, written)
    output_cost = cost_usd(alias, 0, usage.get("output_tokens") or 0)
    span.set_attribute(
        SpanAttributeKey.LLM_COST,
        {
            "input_cost": input_cost,
            "output_cost": output_cost,
            "total_cost": input_cost + output_cost,
        },
    )


def _reachable(uri: str) -> bool:
    try:
        return httpx.get(f"{uri}/health", timeout=2).is_success
    except httpx.HTTPError:
        return False


def connect(uri: str) -> None:
    """Turns tracing on once the tracking server answers, which may be after this process
    started; until then nothing is traced."""
    global enabled
    while True:
        try:
            if _reachable(uri):
                mlflow.set_tracking_uri(uri)
                mlflow.set_experiment("knowledge-assistant")
                mlflow.langchain.autolog()
                mlflow.tracing.configure(span_processors=[price_span])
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
    """Wraps one answer in a root span so its graph and LLM spans share one tagged trace. The
    span's input and output are the trace's request and response, which judges read."""
    if not enabled:
        yield None
        return
    with mlflow.start_span(name="chat_answer") as span:
        span.set_inputs({"messages": [{"role": "user", "content": question}]})
        mlflow.update_current_trace(tags=tags)
        yield span


@contextmanager
def retrieval_trace(question: str) -> Iterator[LiveSpan | None]:
    """A retriever span around one search; its passages are the evidence judges hold an answer
    to."""
    if not enabled:
        yield None
        return
    with mlflow.start_span(name="search", span_type=SpanType.RETRIEVER) as span:
        span.set_inputs({"query": question})
        yield span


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
