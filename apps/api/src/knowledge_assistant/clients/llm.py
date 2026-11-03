"""Chat models served by LiteLLM; the model name is the LiteLLM alias and the usage purpose."""

import asyncio
from collections.abc import Awaitable, Iterable

from langchain_openai import ChatOpenAI

from knowledge_assistant.settings import settings

# LiteLLM's virtual-key budget, and the provider account's credit or quota as its messages state it.
BUDGET_ERRORS = {"budget_exceeded", "insufficient_quota"}
BUDGET_MESSAGES = ("insufficient_quota", "no credits remaining", "exceeded your current quota")


def is_budget_error(error: BaseException) -> bool:
    """A LiteLLM key budget or the provider account's credit is spent."""
    kind = getattr(error, "type", None) or getattr(error, "code", None)
    message = str(error).lower()
    return kind in BUDGET_ERRORS or any(text in message for text in BUDGET_MESSAGES)


def chat_model(
    alias: str,
    *,
    streaming: bool = False,
    reasoning_effort: str | None = None,
    timeout: float = 120,
) -> ChatOpenAI:
    """`reasoning_effort` overrides the effort the alias sets in LiteLLM."""
    return ChatOpenAI(
        model=alias,
        base_url=f"{settings.litellm_url}/v1",
        api_key=settings.litellm_api_key,
        stream_usage=True,
        disable_streaming=not streaming,
        reasoning_effort=reasoning_effort,
        max_retries=0,
        timeout=timeout,
    )


async def gather_calls[T](calls: Iterable[Awaitable[T]]) -> list[T]:
    """Runs model calls together. The first failure cancels the calls still running and waits for
    them to stop, so no call outlives the attempt that made it, then is raised as it was."""
    tasks = [asyncio.ensure_future(call) for call in calls]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
