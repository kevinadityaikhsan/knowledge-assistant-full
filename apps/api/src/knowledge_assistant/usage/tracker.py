"""LangChain callback that totals the usage of one request or indexing stage, from chat model calls
and System One usage events, with LLM metrics."""

import time
from typing import Any
from uuid import UUID

import httpx
import openai
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import LLMResult

from knowledge_assistant.clients.llm import is_budget_error
from knowledge_assistant.metrics import LLM_CALL, LLM_COST, LLM_ERRORS, LLM_TOKENS
from knowledge_assistant.usage.pricing import cost_usd


class UsageTracker(AsyncCallbackHandler):
    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost = 0.0
        self._calls: dict[UUID, tuple[str, float]] = {}

    async def on_chat_model_start(
        self, serialized: dict, messages: list, *, run_id: UUID, **kwargs: Any
    ) -> None:
        purpose = (kwargs.get("metadata") or {}).get("ls_model_name", "unknown")
        self._calls[run_id] = (purpose, time.perf_counter())

    async def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        purpose = self._finish(run_id)
        usage = _usage(response)
        if usage is None:
            return
        details = usage.get("input_token_details") or {}
        cost = cost_usd(
            purpose,
            usage["input_tokens"],
            usage["output_tokens"],
            cache_read=details.get("cache_read") or 0,
            cache_write=details.get("cache_creation") or 0,
        )
        self.input_tokens += usage["input_tokens"]
        self.output_tokens += usage["output_tokens"]
        self.cost += cost
        LLM_TOKENS.labels(purpose, "input").inc(usage["input_tokens"])
        LLM_TOKENS.labels(purpose, "output").inc(usage["output_tokens"])
        LLM_COST.labels(purpose).inc(cost)

    async def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        LLM_ERRORS.labels(self._finish(run_id), error_kind(error)).inc()

    async def on_custom_event(self, name: str, data: Any, *, run_id: UUID, **kwargs: Any) -> None:
        if name != "system_one_usage":
            return
        purpose = data["purpose"]
        tokens_in, tokens_out = data["input_tokens"], data["output_tokens"]
        cost = cost_usd(purpose, tokens_in, tokens_out)
        self.input_tokens += tokens_in
        self.output_tokens += tokens_out
        self.cost += cost
        LLM_TOKENS.labels(purpose, "input").inc(tokens_in)
        LLM_TOKENS.labels(purpose, "output").inc(tokens_out)
        LLM_COST.labels(purpose).inc(cost)

    def totals(self) -> dict:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost, 6),
        }

    def _finish(self, run_id: UUID) -> str:
        purpose, started = self._calls.pop(run_id, ("unknown", time.perf_counter()))
        LLM_CALL.labels(purpose).observe(time.perf_counter() - started)
        return purpose


def _usage(response: LLMResult) -> UsageMetadata | None:
    for generations in response.generations:
        for generation in generations:
            message = getattr(generation, "message", None)
            if message is not None and message.usage_metadata:
                return message.usage_metadata
    return None


def error_kind(error: BaseException) -> str:
    """How a model call failed, for an OpenAI SDK error or a plain HTTP one."""
    if is_budget_error(error):
        return "budget"
    status = getattr(getattr(error, "response", None), "status_code", None)
    if isinstance(error, openai.RateLimitError) or status == 429:
        return "rate_limit"
    if isinstance(error, openai.APITimeoutError | httpx.TimeoutException):
        return "timeout"
    if status is not None and status >= 500:
        return "server"
    return "other"
