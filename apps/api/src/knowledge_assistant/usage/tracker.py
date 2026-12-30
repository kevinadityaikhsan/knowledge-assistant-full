"""A LangChain callback that totals the model usage of one request or indexing stage."""

import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.outputs import LLMResult

from knowledge_assistant.aliases import ALIASES
from knowledge_assistant.clients.llm import error_kind
from knowledge_assistant.metrics import LLM_CALL, LLM_COST, LLM_ERRORS, LLM_TOKENS
from knowledge_assistant.usage.pricing import cost_usd


class UsageTracker(AsyncCallbackHandler):
    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost = 0.0
        # Why each model answer of the stage was refused, in the order the checks refused them.
        self.refused: list[str] = []
        # The models behind the aliases the stage asked, which its activity names as its agents.
        self.models: set[str] = set()
        self._calls: dict[UUID, tuple[str, float]] = {}

    async def on_chat_model_start(
        self, serialized: dict, messages: list, *, run_id: UUID, **kwargs: Any
    ) -> None:
        purpose = (kwargs.get("metadata") or {}).get("ls_model_name", "unknown")
        self.models.add(ALIASES[purpose].model)
        self._calls[run_id] = (purpose, time.perf_counter())

    async def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        purpose = self._finish(run_id)
        message = reply(response)
        if message is None:
            return
        usage = message.usage_metadata
        cost = sum(reply_cost(purpose, message))
        self.input_tokens += usage["input_tokens"]
        self.output_tokens += usage["output_tokens"]
        self.cost += cost
        LLM_TOKENS.labels(purpose, "input").inc(usage["input_tokens"])
        LLM_TOKENS.labels(purpose, "output").inc(usage["output_tokens"])
        LLM_COST.labels(purpose).inc(cost)

    async def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        LLM_ERRORS.labels(self._finish(run_id), error_kind(error)).inc()

    async def on_custom_event(self, name: str, data: Any, *, run_id: UUID, **kwargs: Any) -> None:
        if name == "model_refusals":
            self.refused += data
        if name != "system_one_usage":
            return
        purpose = data["purpose"]
        self.models.add(ALIASES[purpose].model)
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


def reply(response: LLMResult) -> AIMessage | None:
    """The first generated message that reports its token usage."""
    for generations in response.generations:
        for generation in generations:
            message = getattr(generation, "message", None)
            if message is not None and message.usage_metadata:
                return message
    return None


def reply_cost(purpose: str, message: AIMessage) -> tuple[float, float]:
    """The input and output cost of a reply at the service tier that answered it."""
    usage = message.usage_metadata
    tier = message.response_metadata.get("service_tier") or "default"
    # LangChain names a Flex or priority call's cache counts after its tier.
    details = usage.get("input_token_details") or {}
    cache_read = details.get("cache_read") or details.get(f"{tier}_cache_read") or 0
    cache_write = details.get("cache_creation") or details.get(f"{tier}_cache_creation") or 0
    return (
        cost_usd(purpose, usage["input_tokens"], 0, cache_read, cache_write, tier),
        cost_usd(purpose, 0, usage["output_tokens"], tier=tier),
    )
