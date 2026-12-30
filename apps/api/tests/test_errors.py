"""How a failure is told: to the caller of the API, and to the reader of a document's record."""

import httpx
import openai
import pytest
from botocore.exceptions import ConnectionClosedError, EndpointConnectionError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable
from pymongo.errors import ServerSelectionTimeoutError
from redis.exceptions import ConnectionError as RedisDown

from knowledge_assistant.clients import llm
from knowledge_assistant.indexing.pipeline import failure
from knowledge_assistant.shared.errors import ApiError, install_error_handlers

GATEWAY = httpx.Request("POST", "http://litellm/v1/systemone")
FILE_STORE = "http://rustfs:9000"
BUDGET = "The LLM budget is used up."
MODEL = "The model service failed to answer."
SERVICE = "The app couldn't reach one of its services."
APP = "Something went wrong in the app. The log of its worker names the cause."


@pytest.mark.parametrize(
    ("raised", "status", "code"),
    [
        (RedisDown("refused"), 503, "SERVICE_UNAVAILABLE"),
        (ServerSelectionTimeoutError("no server"), 503, "SERVICE_UNAVAILABLE"),
        (ServiceUnavailable("no route"), 503, "SERVICE_UNAVAILABLE"),
        (ConnectionClosedError(endpoint_url=FILE_STORE), 503, "SERVICE_UNAVAILABLE"),
        (httpx.ConnectError("refused"), 503, "SERVICE_UNAVAILABLE"),
        (openai.APIConnectionError(request=GATEWAY), 503, "SERVICE_UNAVAILABLE"),
        (TimeoutError(), 503, "SERVICE_UNAVAILABLE"),
        (ValueError("a defect"), 500, "INTERNAL_ERROR"),
    ],
)
def test_a_service_that_is_down_is_told_apart_from_a_defect(
    raised: Exception, status: int, code: str
) -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/")
    def fail() -> None:
        raise raised

    reply = TestClient(app, raise_server_exceptions=False).get("/")
    assert (reply.status_code, reply.json()["error"]["code"]) == (status, code)


@pytest.mark.parametrize("alias", ["ocr", "extract"])
@pytest.mark.parametrize(
    ("status", "message", "told"),
    [
        (500, "litellm.InternalServerError: The server had an error", MODEL),
        (503, "litellm.ServiceUnavailableError: overloaded", MODEL),
        (429, "litellm.RateLimitError: Rate limit reached for gpt-6-luna", MODEL),
        (408, "litellm.Timeout: Connection timed out after 180.0 seconds.", MODEL),
        (400, ("budget_exceeded", "Budget has been exceeded! Current cost: 5.0"), BUDGET),
        (429, ("insufficient_quota", "You exceeded your current quota"), BUDGET),
        # A message that names a budget under another type is no spent budget.
        (400, ("invalid_request_error", "Budget has been exceeded! Current cost: 5.0"), APP),
        (401, "litellm.AuthenticationError: Incorrect API key provided", APP),
        (400, "litellm.BadRequestError: Unsupported value for reasoning_effort", APP),
        (404, "litellm.NotFoundError: The model does not exist", APP),
        (None, httpx.ReadTimeout("late"), MODEL),
        (None, httpx.ConnectError("refused"), SERVICE),
    ],
)
async def test_a_failed_model_call_is_told_by_its_kind_and_never_by_its_text(
    monkeypatch: pytest.MonkeyPatch,
    alias: str,
    status: int | None,
    message: str | tuple[str, str] | Exception,
    told: str,
) -> None:
    def answer(_: httpx.Request) -> httpx.Response:
        if isinstance(message, Exception):
            raise message
        kind, text = message if isinstance(message, tuple) else (None, message)
        error = {"message": text, "type": kind, "code": str(status)}
        return httpx.Response(status, json={"error": error})

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(llm, "http_client", lambda _: client)
    with pytest.raises(openai.OpenAIError) as failed:
        await llm.chat_model(alias).ainvoke("Read this.")
    assert failure(failed.value) == told


@pytest.mark.parametrize(
    ("error", "told"),
    [
        (httpx.HTTPStatusError("", request=GATEWAY, response=httpx.Response(502)), MODEL),
        (ServerSelectionTimeoutError("no server"), SERVICE),
        (ServiceUnavailable("no route"), SERVICE),
        (EndpointConnectionError(endpoint_url=FILE_STORE), SERVICE),
        (ConnectionClosedError(endpoint_url=FILE_STORE), SERVICE),
        (TimeoutError(), SERVICE),
        (KeyError("summary"), APP),
        (ApiError(422, "EMPTY_DOCUMENT", "No text was found."), "No text was found."),
    ],
    ids=[
        "jev",
        "mongodb",
        "neo4j",
        "file store away",
        "file store stopped during a transfer",
        "embedding",
        "a defect",
        "words of our own",
    ],
)
def test_any_other_failure_is_told_in_words_for_its_reader(error: Exception, told: str) -> None:
    assert failure(error) == told


def test_an_answer_a_check_refuses_is_told_as_the_model_s_with_the_admin_s_next_step() -> None:
    from knowledge_assistant.indexing.page_record import GRID

    told = failure(llm.Refused(f"Page 3: {GRID}"))
    assert told == (
        f"The model's answer failed a check: Page 3: {GRID} A retry asks the model again."
    )
    # What the check found for the model stays in the log, out of the reader's words.
    assert failure(llm.Refused("Passage 2: 1 block miscopied.", "['Fire exits']")) == (
        "The model's answer failed a check: Passage 2: 1 block miscopied. A retry asks the model "
        "again."
    )
    assert failure(ValueError("a defect")) == APP
