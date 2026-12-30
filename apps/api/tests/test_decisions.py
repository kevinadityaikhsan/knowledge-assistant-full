"""System One wire format, validation, retry, and usage boundaries."""

import asyncio
import copy
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from langchain_core.runnables import RunnableLambda
from redis.exceptions import ConnectionError as RedisDown

from knowledge_assistant import decisions
from knowledge_assistant.aliases import ALIASES
from knowledge_assistant.clients.llm import REASKS, is_budget_error
from knowledge_assistant.clients.mock_llm import decision_response
from knowledge_assistant.indexing.resolve import SIMILAR_NAME, judge_merges
from knowledge_assistant.lineage import acting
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


def test_a_score_is_its_probability_weighted_level_read_as_the_nearest() -> None:
    answer = decisions.ScoreAnswer(
        type="score", score=1.48, probabilities={"0": 0.0, "1": 0.52, "2": 0.48}, confidence=0.28
    )
    assert answer.level == 1
    midway = {"0": 0.0, "1": 0.5, "2": 0.5}
    assert (
        decisions.ScoreAnswer(type="score", score=1.5, probabilities=midway, confidence=0.0).level
        == 2
    )


@pytest.mark.parametrize(
    ("score", "probabilities"),
    [(0.2, {"0": 0.0, "1": 0.52, "2": 0.48}), (1.0, {"1": 0.5, "2": 0.5}), (1.0, {"0": 0.9})],
)
def test_a_score_off_its_probabilities_or_levels_is_refused(
    score: float, probabilities: dict[str, float]
) -> None:
    with pytest.raises(ValueError):
        decisions.ScoreAnswer(
            type="score", score=score, probabilities=probabilities, confidence=0.5
        )


def test_a_score_with_other_levels_than_its_question_is_refused() -> None:
    result = decisions.DecisionResult.model_validate(
        {
            "model": "jev-1.16.0",
            "answers": {
                "effort": {
                    "type": "score",
                    "score": 1.0,
                    "probabilities": {"0": 0.0, "1": 1.0},
                    "confidence": 1.0,
                }
            },
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    )
    question = {"type": "score", "instructions": "How much?", "criteria": ["a", "b", "c"]}
    with pytest.raises(ValueError, match="score levels"):
        result.check_questions({"effort": question})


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
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        result = await RunnableLambda(nested).ainvoke({}, config={"callbacks": [tracker]})
    assert result.model == "jev-1.16.0"
    assert result.answers["intent"].choice == "knowledge"
    assert tracker.input_tokens == 50 and tracker.output_tokens == 20
    assert tracker.cost == pytest.approx(50 * 0.042 / 1_000_000)
    assert call_count() == calls_before + 1


@pytest.mark.parametrize(
    ("status", "kind", "spent"),
    [
        (429, "rate_limit_error", False),
        (529, "internal_server_error", False),
        (408, "timeout", False),
        (401, "authentication_error", False),
        (400, "budget_exceeded", True),
        (429, "insufficient_quota", True),
        (402, "invalid_request_error", True),
        # Words that name a budget decide nothing, as only the stated type and status do.
        (400, "invalid_request_error", False),
    ],
)
async def test_every_error_raises_on_the_first_call(
    monkeypatch: pytest.MonkeyPatch, status: int, kind: str, spent: bool
) -> None:
    calls = []
    calls_before = call_count()

    def reject(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        message = "Budget has been exceeded! Current cost: 10.01, Max budget: 10.0"
        error = {"message": message, "type": kind, "param": None, "code": str(status)}
        return httpx.Response(status, json={"error": error})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        with pytest.raises(httpx.HTTPStatusError) as caught:
            await decisions.decide.ainvoke(PAYLOAD)
    assert len(calls) == 1
    assert call_count() == calls_before + 1
    assert is_budget_error(caught.value) is spent


@pytest.mark.parametrize(
    "failure", [httpx.ReadTimeout("Timed out"), asyncio.CancelledError()], ids=["timeout", "cancel"]
)
async def test_a_timeout_or_a_cancelled_call_ends_at_once(
    monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    calls = []

    def fail(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise failure

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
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
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        with pytest.raises(ValueError):
            await decisions.decide.ainvoke(PAYLOAD, config={"callbacks": [tracker]})
    # Each ask is paid for, though every answer is refused and asked again up to its bound.
    assert tracker.input_tokens == 50 * (1 + REASKS) and tracker.cost > 0


@pytest.mark.parametrize("tokens", [-1, 1.5, True, "50"])
async def test_invalid_usage_is_not_silently_coerced(
    monkeypatch: pytest.MonkeyPatch, tokens: object
) -> None:
    raw = decision_response(PAYLOAD).json()
    raw["usage"]["input_tokens"] = tokens
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=raw))
    ) as client:
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        with pytest.raises(ValueError):
            await decisions.decide.ainvoke(PAYLOAD)


async def test_entity_merge_requires_a_conclusive_probability(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    probabilities = [0.99, 0.95, 0.949, 0.5, 0.01]

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["model"] == "decide_indexing"
        assert len(payload["state"]["pairs"]) == len(probabilities)
        raw = decision_response(payload).json()
        for name, probability in zip(payload["questions"], probabilities, strict=True):
            raw["answers"][name]["noul"] = probability
        return httpx.Response(200, json=raw)

    first = {"name": "HR", "type": "department", "aliases": [], "key": "hr"}
    second = {
        "name": "Human Resources",
        "type": "department",
        "aliases": [],
        "key": "human resources",
    }
    tracker = UsageTracker()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        with acting("resolve-run"):
            verdicts = await judge_merges([(first, second)] * len(probabilities), tracker)
    assert verdicts == [True, True, False, False, False]
    # Each judgment is recorded with what it judged, the answer it reads and its cutoff.
    made = list(lineage_records["decisions"].rows.values())
    assert [(d["value"], d["cutoff"], d["outcome"]) for d in made][:3] == [
        (probabilities[0], SIMILAR_NAME, True),
        (probabilities[1], SIMILAR_NAME, True),
        (probabilities[2], SIMILAR_NAME, False),
    ]
    assert made[0]["subject"] == {"of": "entity", "pair": ["hr", "human resources"]}
    assert made[0]["rests_on"][0]["question"] == "pair_1" and made[0]["activity"] == "resolve-run"
    assert lineage_records["answers"].rows[made[0]["rests_on"][0]["answer"]]["task"] == (
        "decide_indexing"
    )
    assert tracker.input_tokens == 50 and tracker.cost > 0


async def test_entity_merge_provider_failure_is_not_a_negative_verdict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reject(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "Invalid credential"})

    item = {"name": "HR", "type": "department", "aliases": [], "key": "hr"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        with pytest.raises(httpx.HTTPStatusError):
            await judge_merges([(item, item)], UsageTracker())


def bad_responses() -> float:
    return decisions.LLM_ERRORS.labels("decide", "refused")._value.get()


@pytest.mark.parametrize("missing", ["usage", "answers"])
async def test_malformed_decisions_are_refused_and_counted(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    raw = decision_response(PAYLOAD).json()
    raw.pop(missing)
    before = bad_responses()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=raw))
    ) as client:
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        with pytest.raises(decisions.Refused):
            await decisions.decide.ainvoke(PAYLOAD)
    assert bad_responses() == before + 1 + REASKS


async def test_a_refusal_is_raised_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []
    monkeypatch.setattr(decisions, "redis", AsyncMock(get=AsyncMock(return_value=None)))
    monkeypatch.setattr(decisions.settings, "llm_mode", "live")

    def refuse(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(429, json={"error": "Too many"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        with pytest.raises(httpx.HTTPStatusError):
            await decisions.decide.ainvoke(PAYLOAD)
    assert len(asked) == 1


def _live(monkeypatch: pytest.MonkeyPatch, redis: object, asked: list, reply: object) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        asked.append(payload)
        return reply(payload)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(decisions, "http_client", lambda _: client)
    monkeypatch.setattr(decisions, "redis", redis)
    monkeypatch.setattr(decisions.settings, "llm_mode", "live")


def _store() -> tuple[dict, AsyncMock]:
    kept: dict[str, str] = {}

    async def keep(key: str, value: str, ex: int) -> None:
        assert ex == decisions.SAVED_SECONDS
        kept[key] = value

    return kept, AsyncMock(get=AsyncMock(side_effect=kept.get), set=AsyncMock(side_effect=keep))


async def test_the_same_decision_is_asked_and_billed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[dict] = []
    _, redis = _store()
    _live(monkeypatch, redis, asked, decision_response)
    first = await decisions.decide.ainvoke(PAYLOAD)
    tracker = UsageTracker()
    again = await decisions.decide.ainvoke(PAYLOAD, config={"callbacks": [tracker]})
    assert again == first and len(asked) == 1 and tracker.cost == 0
    changed = copy.deepcopy(PAYLOAD)
    changed["questions"]["intent"]["instructions"] = "Choose another way."
    await decisions.decide.ainvoke(changed)
    assert len(asked) == 2
    monkeypatch.setitem(ALIASES, "decide", ALIASES["decide"]._replace(model="typesafe/jev-next"))
    await decisions.decide.ainvoke(PAYLOAD)
    assert len(asked) == 3


async def test_a_run_reads_its_decisions_from_the_kept_answers_and_never_from_the_cache(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    asked: list[dict] = []
    saved, redis = _store()
    _live(monkeypatch, redis, asked, decision_response)
    with acting("run-1"):
        first = await decisions.decide.ainvoke(PAYLOAD)
    tracker = UsageTracker()
    with acting("run-2"):
        again = await decisions.decide.ainvoke(PAYLOAD, config={"callbacks": [tracker]})
    # The second run rests on the first run's answer, which it neither asks for nor pays again.
    assert len(asked) == 1 and not saved and tracker.cost == 0
    assert again.answer == first.answer and again.answers == first.answers
    kept = lineage_records["answers"].rows[first.answer]
    assert kept["activities"] == ["run-1", "run-2"] and kept["asked"] == PAYLOAD


async def test_an_invalid_answer_is_never_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    kept, redis = _store()
    _live(monkeypatch, redis, [], lambda _: httpx.Response(200, json={"answers": {}}))
    with pytest.raises((KeyError, ValueError)):
        await decisions.decide.ainvoke(PAYLOAD)
    assert kept == {}


async def test_a_decision_whose_saved_answers_cannot_be_read_fails_and_asks_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list = []
    down = AsyncMock(side_effect=RedisDown("down"))
    _live(monkeypatch, AsyncMock(get=down, set=down), asked, decision_response)
    with pytest.raises(RedisDown):
        await decisions.decide.ainvoke(PAYLOAD)
    assert asked == []


async def test_a_refused_decision_is_kept_in_the_asking_steps_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = decision_response(PAYLOAD).json()
    raw.pop("answers")
    tracker = UsageTracker()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=raw))
    ) as client:
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        with pytest.raises(decisions.Refused):
            await decisions.decide.ainvoke(PAYLOAD, config={"callbacks": [tracker]})
    assert len(tracker.refused) == 1 + REASKS
    assert all("decision model" in reason for reason in tracker.refused)


async def test_a_kept_decision_holds_every_try_its_checks_judged(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    good = decision_response(PAYLOAD).json()
    bad = {**good, "answers": {}}
    replies = iter([bad, good])
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=next(replies)))
    ) as client:
        monkeypatch.setattr(decisions, "http_client", lambda _: client)
        with acting("run-1"):
            result = await decisions.decide.ainvoke(PAYLOAD)
    kept = lineage_records["answers"].rows[result.answer]
    # The refused answer stays beside the one that passed, as every model step keeps its tries.
    assert [try_["answers"] for try_ in kept["tries"]] == [{}, good["answers"]]
    assert kept["answer"]["answers"] == good["answers"]
