"""MLflow tracing of LangChain and LangGraph runs; off when the tracking server is unreachable."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import mlflow
from mlflow.entities import LiveSpan

from knowledge_assistant.settings import settings

logger = logging.getLogger(__name__)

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


def _reachable(uri: str) -> bool:
    try:
        return httpx.get(f"{uri}/health", timeout=2).is_success
    except httpx.HTTPError:
        return False


def setup() -> None:
    global enabled
    uri = settings.mlflow_tracking_uri
    if not uri or not _reachable(uri):
        logger.info("MLflow tracing is off: no tracking server at %s", uri or "(unset)")
        return
    mlflow.set_tracking_uri(uri)
    mlflow.set_experiment("knowledge-assistant")
    mlflow.langchain.autolog()
    enabled = True
    logger.info("MLflow tracing is on: %s", uri)


@contextmanager
def chat_trace(tags: dict[str, str]) -> Iterator[str | None]:
    """Wraps one answer in a root span so its graph and LLM spans share one tagged trace."""
    if not enabled:
        yield None
        return
    with mlflow.start_span(name="chat_answer"):
        mlflow.update_current_trace(tags=tags)
        yield mlflow.get_active_trace_id()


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
