import httpx
import openai

from knowledge_assistant.chat.stream import failure
from knowledge_assistant.usage.tracker import error_kind

NO_CREDIT = (
    "litellm.RateLimitError: RateLimitError: OpenAIException - You have no credits remaining. "
    "Add credits to continue using the API."
)


def _status_error(
    status: int,
    kind: str,
    message: str = "upstream error",
    error_class: type[openai.APIStatusError] = openai.APIStatusError,
) -> openai.APIStatusError:
    request = httpx.Request("POST", "http://litellm:4000/v1/chat/completions")
    body = {"message": message, "type": kind, "code": str(status)}
    response = httpx.Response(status, request=request, json={"error": body})
    return error_class(message, response=response, body=body)


def test_spent_budget_has_its_own_error_code() -> None:
    spent = [
        _status_error(422, "budget_exceeded"),
        _status_error(429, "insufficient_quota"),
        _status_error(429, "throttling_error", NO_CREDIT),
    ]
    assert [failure(error)["code"] for error in spent] == ["LLM_BUDGET_EXCEEDED"] * 3


def test_other_failures_are_upstream_errors() -> None:
    assert failure(_status_error(429, "throttling_error", "Rate limit reached"))["code"] == (
        "UPSTREAM_ERROR"
    )
    assert failure(_status_error(500, "internal_server_error"))["code"] == "UPSTREAM_ERROR"
    assert failure(TimeoutError())["code"] == "UPSTREAM_ERROR"


def test_mcp_task_groups_preserve_the_budget_error_code() -> None:
    grouped = ExceptionGroup(
        "MCP session", [ExceptionGroup("transport", [_status_error(429, "insufficient_quota")])]
    )
    assert failure(grouped)["code"] == "LLM_BUDGET_EXCEEDED"


def test_metrics_tell_a_spent_budget_from_a_rate_limit() -> None:
    spent = _status_error(429, "throttling_error", NO_CREDIT, openai.RateLimitError)
    limited = _status_error(429, "throttling_error", "Rate limit reached", openai.RateLimitError)
    assert [error_kind(spent), error_kind(limited)] == ["budget", "rate_limit"]
