"""System One wire format, validation, retry, and usage boundaries."""

import asyncio
import copy
import json

import httpx
import pytest
from langchain_core.runnables import RunnableLambda

from knowledge_assistant.clients import decisions
from knowledge_assistant.clients.llm import is_budget_error
from knowledge_assistant.clients.mock_llm import decision_response
from knowledge_assistant.indexing.resolve import _judge
from knowledge_assistant.usage.tracker import UsageTracker

PAYLOAD = {
    "model": "decide",
    "state": {"message": "Which policy covers leave?"},
    "questions": {
        "intent": {
            "type": "choice",
            "instructions": "Choose the request intent.",
            "criteria": {"knowledge": "A policy question.", "catalog": "A document search."},
        }
    },
}


def test_rounded_provider_distributions_are_valid() -> None:
    answer = decisions.ChoiceAnswer(
        type="choice",
        choice="low",
        probabilities={"low": 0.56, "medium": 0.39, "high": 0.04},
        confidence=0.34,
    )
    assert answer.choice == "low"


async def test_native_wire_format_and_inherited_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    def capture(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://litellm:4000/typesafe/v1/systemone"
        assert request.headers["authorization"] == "Bearer test"
        assert json.loads(request.content) == {**PAYLOAD, "model": "jev-1.14.0"}
        return decision_response(PAYLOAD)

    tracker = UsageTracker()

    async def nested(_: dict) -> decisions.DecisionResult:
        return await decisions.decide.ainvoke(PAYLOAD)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        result = await RunnableLambda(nested).ainvoke({}, config={"callbacks": [tracker]})
    assert result.model == "jev-1.14.0"
    assert result.answers["intent"].choice == "knowledge"
    assert tracker.input_tokens == 50 and tracker.output_tokens == 20
    assert tracker.cost == pytest.approx(50 * 0.042 / 1_000_000)


@pytest.mark.parametrize(
    ("status", "body", "attempts", "spent"),
    [
        (429, "Rate limit reached", 2, False),
        (529, "Temporarily overloaded", 2, False),
        (401, "Invalid credentials", 1, False),
        (400, "Budget has been exceeded! Current cost: 10.01, Max budget: 10.0", 1, True),
        (429, "credit_balance_exhausted", 1, True),
        (402, "insufficient_quota", 1, True),
        (402, "Payment Required", 1, True),
    ],
)
async def test_retry_and_budget_boundaries(
    monkeypatch: pytest.MonkeyPatch, status: int, body: str, attempts: int, spent: bool
) -> None:
    calls, delays = [], []

    def reject(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={"error": body}, headers={"retry-after": "100"})

    async def sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(decisions.asyncio, "sleep", sleep)
    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        with pytest.raises(httpx.HTTPStatusError) as caught:
            await decisions.decide.ainvoke(PAYLOAD)
    assert len(calls) == attempts
    assert delays == [2] * (attempts - 1)
    assert is_budget_error(caught.value) is spent


@pytest.mark.parametrize("cancelled", [False, True])
async def test_transport_timeout_retries_but_cancellation_stops(
    monkeypatch: pytest.MonkeyPatch, cancelled: bool
) -> None:
    calls = []

    def fail(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if cancelled:
            raise asyncio.CancelledError
        raise httpx.ReadTimeout("Timed out", request=request)

    async def sleep(_: float) -> None:
        return None

    monkeypatch.setattr(decisions.asyncio, "sleep", sleep)
    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        with pytest.raises(asyncio.CancelledError if cancelled else httpx.ReadTimeout):
            await decisions.decide.ainvoke(PAYLOAD)
    assert len(calls) == (1 if cancelled else 2)


@pytest.mark.parametrize(
    "change",
    [
        {"answers": {}},
        {"answers": {"intent": {"type": "noul", "noul": 0.9}}},
        {"choice": "unknown"},
        {"confidence": 1.1},
        {"confidence": 0.1},
        {"confidence": True},
        {"confidence": "0.98"},
        {"probabilities": {"knowledge": 0.2, "catalog": 0.8}},
        {"probabilities": {"knowledge": 0.8, "catalog": 0.8}},
        {"probabilities": {"knowledge": 0.99, "other": 0.01}},
        {"probabilities": {"knowledge": float("nan"), "catalog": 0.01}},
    ],
)
async def test_invalid_answers_are_rejected_but_returned_usage_is_counted(
    monkeypatch: pytest.MonkeyPatch, change: dict
) -> None:
    raw = copy.deepcopy(decision_response(PAYLOAD).json())
    if "answers" in change:
        raw.update(change)
    else:
        raw["answers"]["intent"].update(change)

    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=json.dumps(raw))

    tracker = UsageTracker()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        with pytest.raises(ValueError):
            await decisions.decide.ainvoke(PAYLOAD, config={"callbacks": [tracker]})
    assert tracker.input_tokens == 50 and tracker.cost > 0


@pytest.mark.parametrize("tokens", [-1, 1.5, True, "50"])
async def test_invalid_usage_is_not_silently_coerced(
    monkeypatch: pytest.MonkeyPatch, tokens: object
) -> None:
    raw = decision_response(PAYLOAD).json()
    raw["usage"]["input_tokens"] = tokens
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=raw))
    ) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        with pytest.raises(ValueError):
            await decisions.decide.ainvoke(PAYLOAD)


async def test_entity_merge_requires_a_conclusive_probability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probabilities = [0.99, 0.95, 0.949, 0.5, 0.01]

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["model"] == "jev-1.14.0"
        assert len(payload["state"]["pairs"]) == len(probabilities)
        raw = decision_response(payload).json()
        for name, probability in zip(payload["questions"], probabilities, strict=True):
            raw["answers"][name]["noul"] = probability
        return httpx.Response(200, json=raw)

    first = {"name": "HR", "type": "department", "aliases": []}
    second = {"name": "Human Resources", "type": "department", "aliases": []}
    tracker = UsageTracker()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        verdicts = await _judge([(first, second)] * len(probabilities), tracker)
    assert verdicts == [True, True, False, False, False]
    assert tracker.input_tokens == 50 and tracker.cost > 0


async def test_entity_merge_provider_failure_is_not_a_negative_verdict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reject(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "Invalid credential"})

    item = {"name": "HR", "type": "department", "aliases": []}
    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        with pytest.raises(httpx.HTTPStatusError):
            await _judge([(item, item)], UsageTracker())
