"""Chat models served by LiteLLM, named by alias, with canned responses in mock mode."""

import asyncio
from collections.abc import Awaitable, Iterable
from functools import lru_cache

import httpx
import openai
from langchain_openai import ChatOpenAI

from knowledge_assistant.clients.mock_llm import respond
from knowledge_assistant.settings import settings

# The aliases the API and worker call, each defined in infra/litellm/config.yaml.
ALIASES = (
    "chat",
    "analyze",
    "ocr",
    "split",
    "extract",
    "suggest",
    "review",
    "coverage",
    "specify",
    "summarize",
    "title",
    "memory",
)
# Background aliases try the Flex tier for up to these seconds, as LiteLLM sets, before standard.
FLEX_TIMEOUTS = {
    "ocr": 180,
    "split": 180,
    "extract": 180,
    "suggest": 180,
    "review": 900,
    "coverage": 180,
    "specify": 900,
}
# LiteLLM's virtual-key budget, and the provider account's credit or quota as its messages state it.
BUDGET_ERRORS = {"budget_exceeded", "insufficient_quota", "credit_balance_exhausted"}
BUDGET_MESSAGES = (
    "budget_exceeded",
    "budget has been exceeded",
    "budget exceeded",
    "insufficient_quota",
    "credit_balance_exhausted",
    "spend_limit_exceeded",
    "no credits remaining",
    "exceeded your current quota",
    "insufficient credit",
    "not enough credits",
)


def is_budget_error(error: BaseException) -> bool:
    """A LiteLLM key budget or a provider account's credit is spent."""
    if isinstance(error, BaseExceptionGroup):
        return any(is_budget_error(cause) for cause in error.exceptions)
    kind = getattr(error, "type", None) or getattr(error, "code", None)
    response = getattr(error, "response", None)
    if isinstance(response, httpx.Response) and response.status_code == 402:
        return True
    body = response.text if isinstance(response, httpx.Response) else ""
    message = f"{error} {body}".lower()
    return kind in BUDGET_ERRORS or any(text in message for text in BUDGET_MESSAGES)


def error_kind(error: BaseException) -> str:
    """How a model call failed, for an OpenAI SDK error or a plain HTTP one."""
    if is_budget_error(error):
        return "budget"
    status = getattr(getattr(error, "response", None), "status_code", None)
    if isinstance(error, openai.RateLimitError) or status == 429:
        return "rate_limit"
    if isinstance(error, openai.APITimeoutError | httpx.TimeoutException) or status == 408:
        return "timeout"
    if status is not None and status >= 500:
        return "server"
    return "other"


@lru_cache
def http_client(mode: str) -> httpx.AsyncClient:
    """One connection pool for every model call, answering in process in mock mode."""
    return httpx.AsyncClient(transport=httpx.MockTransport(respond) if mode == "mock" else None)


@lru_cache
def _sync_http_client(mode: str) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(respond) if mode == "mock" else None)


def chat_model(
    alias: str,
    *,
    streaming: bool = False,
    reasoning_effort: str | None = None,
    timeout: float = 120,
) -> ChatOpenAI:
    """`reasoning_effort` overrides the effort the alias sets in LiteLLM."""
    # A Flex alias waits out its Flex attempt before `timeout` bounds the standard-tier call.
    timeout += FLEX_TIMEOUTS.get(alias, 0)
    return ChatOpenAI(
        model=alias,
        base_url=f"{settings.litellm_url}/v1",
        api_key=settings.litellm_api_key,
        http_async_client=http_client(settings.llm_mode),
        http_client=_sync_http_client(settings.llm_mode),
        streaming=streaming,
        stream_usage=True,
        disable_streaming=not streaming,
        reasoning_effort=reasoning_effort,
        max_retries=0,
        timeout=timeout,
        use_responses_api=True if alias == "ocr" else None,
        store=False if alias == "ocr" else None,
    )


async def gather_calls[T](calls: Iterable[Awaitable[T]]) -> list[T]:
    """Runs model calls together, cancelling and awaiting the rest when the first one fails."""
    tasks = [asyncio.ensure_future(call) for call in calls]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
