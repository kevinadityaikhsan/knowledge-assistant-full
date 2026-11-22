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
from knowledge_assistant.indexing.resolve import judge_merges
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


def call_count() -> float:
    return next(
        sample.value
        for sample in decisions.LLM_CALL.labels("decide").collect()[0].samples
        if sample.name.endswith("_count")
    )


def test_rounded_provider_distributions_are_valid() -> None:
    answer = decisions.ChoiceAnswer(
        type="choice",
        choice="low",
        probabilities={"low": 0.56, "medium": 0.39, "high": 0.04},
        confidence=0.34,
    )
    assert answer.choice == "low"


async def test_native_wire_format_and_inherited_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    calls_before = call_count()

    def capture(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://litellm:4000/v1/systemone"
        assert request.headers["authorization"] == "Bearer test"
        assert json.loads(request.content) == PAYLOAD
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
    assert call_count() == calls_before + 1


@pytest.mark.parametrize(
    ("status", "body", "spent"),
    [
        (429, "Rate limit reached", False),
        (529, "Temporarily overloaded", False),
        (401, "Invalid credentials", False),
        (400, "Budget has been exceeded! Current cost: 10.01, Max budget: 10.0", True),
        (429, "credit_balance_exhausted", True),
        (402, "insufficient_quota", True),
        (402, "Payment Required", True),
    ],
)
async def test_litellm_retries_so_errors_raise_after_one_call(
    monkeypatch: pytest.MonkeyPatch, status: int, body: str, spent: bool
) -> None:
    calls = []
    calls_before = call_count()

    def reject(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={"error": body})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        with pytest.raises(httpx.HTTPStatusError) as caught:
            await decisions.decide.ainvoke(PAYLOAD)
    assert len(calls) == 1
    assert call_count() == calls_before + 1
    assert is_budget_error(caught.value) is spent


@pytest.mark.parametrize(
    "failure", [httpx.ReadTimeout("Timed out"), asyncio.CancelledError()], ids=["timeout", "cancel"]
)
async def test_timeouts_and_cancellation_end_the_call(
    monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    calls = []

    def fail(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise failure

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        with pytest.raises(type(failure)):
            await decisions.decide.ainvoke(PAYLOAD)
    assert len(calls) == 1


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
        assert payload["model"] == "merge"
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
        verdicts = await judge_merges([(first, second)] * len(probabilities), tracker)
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
            await judge_merges([(item, item)], UsageTracker())


def bad_responses() -> float:
    return decisions.LLM_ERRORS.labels("decide", "bad_response")._value.get()


@pytest.mark.parametrize("missing", ["usage", "answers"])
async def test_malformed_decisions_count_as_failed_calls(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    raw = decision_response(PAYLOAD).json()
    raw.pop(missing)
    before = bad_responses()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=raw))
    ) as client:
        monkeypatch.setattr(decisions, "_http_client", lambda _: client)
        with pytest.raises((KeyError, ValueError)):
            await decisions.decide.ainvoke(PAYLOAD)
    assert bad_responses() == before + 1
