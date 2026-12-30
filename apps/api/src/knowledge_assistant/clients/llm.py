"""Chat models served by LiteLLM, named by alias, with canned responses in mock mode."""

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Iterable
from functools import lru_cache

import httpx
import openai
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from knowledge_assistant.aliases import ALIASES
from knowledge_assistant.clients import model_queue
from knowledge_assistant.clients.mock_llm import respond
from knowledge_assistant.metrics import LLM_ERRORS
from knowledge_assistant.settings import settings

# Calls no one waits on, which stand behind every call someone waits on.
BACKGROUND = {alias for alias, found in ALIASES.items() if found.flex} | {"decide_indexing"}
# Each provider account's requests and tokens a second, which every call to it shares.
LIMITS = {
    "openai": (settings.openai_requests_per_minute / 60, settings.openai_tokens_per_minute / 60),
    "typesafe": (settings.typesafe_requests_per_second, settings.typesafe_tokens_per_second),
}
CHARS_PER_TOKEN = 3
# A page picture counts as this many tokens, above luna's whole page readings' share for it.
PICTURE_TOKENS = 2_500
# The content parts that carry a picture, in the Responses and the Chat Completions formats.
PICTURE_PARTS = {"input_image", "image_url"}
# The error types LiteLLM states when a virtual key's budget or an account's credit is spent.
BUDGET_ERRORS = {"budget_exceeded", "insufficient_quota"}


# The faults of a provider that pass, which a later call can find gone.
PASSING = {"rate_limit", "timeout", "server"}
logger = logging.getLogger(__name__)


class Refused(ValueError):
    """A model's answer that a check refuses, its reason in words for the reader and its detail."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason} {detail}".strip())
        self.reason, self.detail = reason, detail


# A reading asked for afresh can lose what the refused one had right, so a retry corrects it.
CORRECTION = """The checks refused this answer: {faults}
Give the whole answer again with these faults put right, and leave everything they do not concern
as it is."""
# An answer of parts is put right part by part, so the parts that passed stand as given.
REPAIR = """The checks refused these parts of this answer: {faults}
Give only the parts these faults name, each put right and named by the same id or number as in this
answer; every other part stands as given."""
# How often a refused answer is asked again with its faults, in every environment.
REASKS = 3


def corrected(
    answers: list[BaseModel], refused: Refused | None, parts: bool = False
) -> list[tuple[str, str]]:
    """The refused answer and its faults for a retry to put right, or nothing on a first ask."""
    if refused is None or not answers:
        return []
    # The refusal's words are its reason and its detail, as a retry needs both to put it right.
    asked = (REPAIR if parts else CORRECTION).format(faults=refused)
    return [("ai", answers[-1].model_dump_json()), ("human", asked)]


def _error_type(error: BaseException) -> str | None:
    """An error's type as LiteLLM states it, on an OpenAI SDK error or in an HTTP error's body."""
    if isinstance(found := getattr(error, "type", None), str):
        return found
    response = getattr(error, "response", None)
    if not isinstance(response, httpx.Response):
        return None
    try:
        body = response.json()
    except (ValueError, httpx.ResponseNotRead):
        return None
    detail = body.get("error") if isinstance(body, dict) else None
    return detail.get("type") if isinstance(detail, dict) else None


def is_budget_error(error: BaseException) -> bool:
    """A LiteLLM key budget or a provider account's credit is spent, as status or type states."""
    if isinstance(error, BaseExceptionGroup):
        return any(is_budget_error(cause) for cause in error.exceptions)
    response = getattr(error, "response", None)
    if isinstance(response, httpx.Response) and response.status_code == 402:
        return True
    return _error_type(error) in BUDGET_ERRORS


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


def _measured(part: object) -> tuple[int, int]:
    """The pictures and the characters of text a request body holds, each picture part whole."""
    if isinstance(part, dict):
        if part.get("type") in PICTURE_PARTS:
            return 1, 0
        found = [_measured(value) for value in part.values()]
    elif isinstance(part, list):
        found = [_measured(value) for value in part]
    else:
        return 0, len(str(part))
    return sum(pictures for pictures, _ in found), sum(text for _, text in found)


def _call(request: httpx.Request) -> model_queue.Call:
    """A request's place in its model's line, sized by its text and its pictures."""
    body = json.loads(request.content)
    alias = body["model"]
    pictures, text = _measured(body)
    tokens = text / CHARS_PER_TOKEN + pictures * PICTURE_TOKENS
    account = ALIASES[alias].account
    return model_queue.Call(account, tokens, *LIMITS[account], background=alias in BACKGROUND)


async def _turn(request: httpx.Request) -> None:
    await model_queue.wait(_call(request))


def _turn_blocking(request: httpx.Request) -> None:
    model_queue.wait_blocking(_call(request))


async def ask_checked[T](
    task: str, attempt: Callable[[Refused | None], Awaitable[T]], refusals: list[str] | None = None
) -> T:
    """A model call with its checks, a refusal or a passing fault asked again, each one counted."""
    refused: Refused | None = None
    left = REASKS
    while True:
        try:
            return await attempt(refused)
        except Refused as error:
            LLM_ERRORS.labels(task, "refused").inc()
            if refusals is not None:
                refusals.append(error.reason)
            logger.warning("%s: a model's answer was refused: %s", task, error)
            if not left:
                raise
            refused = error
        except Exception as error:
            if not (left and settings.repeats_provider_faults and error_kind(error) in PASSING):
                raise
            logger.warning("%s: the provider failed in passing: %s", task, error)
        left -= 1


@lru_cache
def http_client(mode: str) -> httpx.AsyncClient:
    """One connection pool for every model call, each sent at its turn in line."""
    if mode == "mock":
        return httpx.AsyncClient(transport=httpx.MockTransport(respond))
    return httpx.AsyncClient(event_hooks={"request": [_turn]})


@lru_cache
def _sync_http_client(mode: str) -> httpx.Client:
    if mode == "mock":
        return httpx.Client(transport=httpx.MockTransport(respond))
    return httpx.Client(event_hooks={"request": [_turn_blocking]})


def chat_model(
    alias: str,
    *,
    streaming: bool = False,
    reasoning_effort: str | None = None,
    deadline: float | None = None,
) -> ChatOpenAI:
    """`reasoning_effort` overrides the alias's effort, and `deadline` is a caller's own, sooner."""
    # The client waits as long as LiteLLM may take, its Flex attempt and fallback included.
    seconds = ALIASES[alias].seconds
    timeout = seconds if deadline is None else min(deadline, seconds)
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
    )


def request_key(alias: str, *parts: str | type[BaseModel]) -> str:
    """The identity of a request, which changes with its model, prompt, answer schema or input."""
    texts = [
        part if isinstance(part, str) else json.dumps(part.model_json_schema(), sort_keys=True)
        for part in parts
    ]
    return hashlib.sha256("\n".join([ALIASES[alias].model, *texts]).encode()).hexdigest()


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


async def finish_calls[T](calls: Iterable[Callable[[], Awaitable[T]]], at_once: int) -> list[T]:
    """Runs calls whose answers are kept, and raises the first failure once they have ended."""
    pending = enumerate(calls)
    answers: dict[int, T] = {}
    failures: list[Exception] = []

    async def work() -> None:
        # The first failure starts no further call, while the running ones finish and are kept.
        while not failures:
            # The last call can hold a page's file, which is freed before the next one is read.
            call = None
            try:
                number, call = next(pending)
                answers[number] = await call()
            except StopIteration:
                return
            except Exception as error:
                failures.append(error)

    await asyncio.gather(*(work() for _ in range(at_once)))
    if failures:
        raise failures[0]
    return [answers[number] for number in sorted(answers)]
