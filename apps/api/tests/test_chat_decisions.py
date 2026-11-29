"""Chat routing, question preparation, fallbacks, and semantic refusals."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import openai
import pytest
from bson import ObjectId
from langchain_core.callbacks import BaseCallbackHandler

from knowledge_assistant.chat import evidence, stream
from knowledge_assistant.chat import graph as chat_graph
from knowledge_assistant.chat.analysis import (
    QUESTIONS,
    Analysis,
    PreparedQuestion,
    decision_context,
)
from knowledge_assistant.clients import llm
from knowledge_assistant.clients.mock_llm import RESPONSES, decision_response, respond
from knowledge_assistant.tables import agent as table_agent
from knowledge_assistant.usage.tracker import UsageTracker

STATE = {
    "chatroom_id": str(ObjectId()),
    "context_memory": {"summary": "", "through": None, "through_id": None},
    "question": "What is the deadline for this form?",
    "space_ids": ["finance"],
    "memory": "The user is a Grade M2 manager.",
    "history": [("human", "I use the EC-01 expense form.")],
    "document_names": ["Travel Policy.pdf"],
    "document_ids": ["aaaaaaaaaaaaaaaaaaaaaaaa"],
}

SOURCE = {
    "filename": "Travel Policy.pdf",
    "page_start": 1,
    "page_end": 1,
    "text": "Claims must be submitted within 30 days.",
    "space_id": "finance",
}


def change_choice(raw: dict, name: str, selected: str, confidence: float = 0.99) -> None:
    answer = raw["answers"][name]
    count = len(answer["probabilities"])
    top = confidence * (1 - 1 / count) + 1 / count
    answer.update(
        choice=selected,
        confidence=confidence,
        probabilities={
            key: top if key == selected else (1 - top) / (count - 1)
            for key in answer["probabilities"]
        },
    )


@pytest.fixture(autouse=True)
def conversation_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        table_agent,
        "documents",
        SimpleNamespace(find=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[]))),
    )
    monkeypatch.setattr(
        chat_graph, "space_catalog", AsyncMock(return_value={"finance": {"name": "Finance"}})
    )
    monkeypatch.setattr(
        chat_graph, "recall", AsyncMock(return_value=(STATE["memory"], STATE["history"]))
    )


@pytest.fixture
def retrieval(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    search = AsyncMock(return_value=[SOURCE])
    monkeypatch.setattr(chat_graph, "search", search)
    monkeypatch.setattr(chat_graph, "catalog_sources", AsyncMock(return_value=[SOURCE]))
    return search


def task(request: httpx.Request, payload: dict) -> str:
    """The alias of a chat request, or the System One task of a decision request."""
    return "decide" if request.url.path.endswith("/systemone") else payload["model"]


@pytest.mark.parametrize("intent", ["knowledge", "catalog"])
async def test_accepted_decisions_prepare_only_text_and_preserve_context(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, intent: str
) -> None:
    requests = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append({**payload, "model": task(request, payload)})
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            if "intent" in raw["answers"]:
                change_choice(raw, "language", "id")
                change_choice(raw, "intent", intent)
            return httpx.Response(200, json=raw)
        return respond(request)

    tracker = UsageTracker()
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(STATE, config={"callbacks": [tracker]})
    assert final["status"] == "completed" and final["analysis"].language == "id"
    expected = ["decide", "analyze", *(["decide"] if intent == "knowledge" else []), "chat"]
    assert [r["model"] for r in requests] == expected
    context = requests[0]["state"]
    assert context["room_summary"] == STATE["memory"]
    assert context["selected_documents"] == STATE["document_names"]
    assert context["enabled_spaces"] == "Finance"
    assert context["history"][0][1] == STATE["history"][0][1]
    schema = requests[1]["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == set(PreparedQuestion.model_fields)
    count = len(expected)
    assert tracker.input_tokens == count * 50 and tracker.output_tokens == count * 20
    if intent == "knowledge":
        assert retrieval.await_args.args[2:] == (["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
    else:
        assert not retrieval.called


@pytest.mark.parametrize("unsafe", [False, True])
async def test_confident_refusals_skip_preparation_and_retrieval(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, unsafe: bool
) -> None:
    calls = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(task(request, payload))
        raw = decision_response(payload).json()
        raw["answers"]["in_scope"]["noul"] = 0.01
        raw["answers"]["unsafe"]["noul"] = 0.99 if unsafe else 0.01
        change_choice(raw, "language", "id")
        change_choice(raw, "reasoning_effort", "high", confidence=0.1)
        return httpx.Response(200, json=raw)

    room = {"_id": ObjectId(), "space_ids": ["finance"], "memory": STATE["context_memory"]}
    run = stream.AnswerRun(room, {"_id": ObjectId()}, "A request", None)
    run.visualization_requested = True
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        events = [event async for event in run.graph_events()]
    assert run.status == "refused" and run.guarded is unsafe
    assert run.language == "id" and any("Saya" in json.dumps(event) for event in events)
    assert calls == ["decide"] and not retrieval.called
    assert run.tracker.input_tokens == 50


@pytest.mark.parametrize(
    "ambiguous",
    [*(name for name in QUESTIONS if name != "follows_visual"), "malformed", "unavailable"],
)
async def test_uncertain_or_failed_decisions_use_full_luna_analysis(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, ambiguous: str
) -> None:
    requests = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append({**payload, "model": task(request, payload)})
        if task(request, payload) == "decide":
            if ambiguous == "unavailable":
                return httpx.Response(401, json={"error": "Invalid credentials"})
            if "evidence_sufficient" in payload["questions"]:
                return decision_response(payload)
            raw = decision_response(payload).json()
            if ambiguous == "malformed":
                raw["answers"] = {}
            elif ambiguous in {"in_scope", "unsafe"}:
                raw["answers"][ambiguous]["noul"] = 0.5
            else:
                answer = raw["answers"][ambiguous]
                change_choice(raw, ambiguous, answer["choice"], confidence=0.1)
            return httpx.Response(200, json=raw)
        return respond(request)

    tracker = UsageTracker()
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(STATE, config={"callbacks": [tracker]})
    assert final["status"] == "completed"
    schema = requests[1]["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == set(chat_graph.Analysis.model_fields)
    assert "unsafe" in schema["required"]
    assert tracker.input_tokens == (100 if ambiguous == "unavailable" else 200)


@pytest.mark.parametrize(("language", "follows"), [("en", True), ("id", True), ("en", False)])
async def test_a_visual_reference_keeps_its_state_and_a_topic_switch_drops_it(
    monkeypatch: pytest.MonkeyPatch, language: str, follows: bool
) -> None:
    saved = {"task": "trend", "sql": "SELECT * FROM a3", "tables": [{"alias": "a3"}]}
    previous = {
        "id": "view",
        "visualization": {"activities": [{"content": {"views": [{"state": saved}]}}]},
    }
    analysis = Analysis(
        in_scope=True,
        unsafe=False,
        intent="knowledge",
        language=language,
        reasoning_effort="low",
        follows_visual=follows,
        catalog_topic="",
        question="Question",
        entity_keywords=[],
        theme_keywords=[],
    )
    monkeypatch.setattr(chat_graph, "get_stream_writer", lambda: lambda _: None)
    monkeypatch.setattr(chat_graph, "analyze_question", AsyncMock(return_value=analysis))
    state = {**STATE, "previous_visualization": previous}
    result = await chat_graph.analyze(state)
    assert result.get("visualization_target") == ("view" if follows else None)
    assert decision_context({**state, **result})["latest_visual"] == ([saved] if follows else [])


async def test_exhausted_key_budget_never_falls_back_to_luna(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock
) -> None:
    calls = []

    def reject(request: httpx.Request) -> httpx.Response:
        calls.append(task(request, json.loads(request.content)))
        message = "Budget has been exceeded! Current cost: 10.01, Max budget: 10.0"
        error = {"message": message, "type": "budget_exceeded", "param": None, "code": "400"}
        return httpx.Response(400, json={"error": error})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        with pytest.raises(httpx.HTTPStatusError):
            await chat_graph.graph.ainvoke(STATE)
    assert calls == ["decide"] and not retrieval.called


async def test_user_effort_override_wins_over_uncertain_model_effort(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock
) -> None:
    requests = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append({**payload, "model": task(request, payload)})
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            change_choice(raw, "reasoning_effort", "low", confidence=0.1)
            return httpx.Response(200, json=raw)
        return respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke({**STATE, "effort_override": "high"})
    assert final["reasoning_effort"] == "high"
    assert requests[-1]["reasoning_effort"] == "high"
    assert set(requests[1]["response_format"]["json_schema"]["schema"]["properties"]) == set(
        PreparedQuestion.model_fields
    )


@pytest.mark.parametrize("unresolved", [False, True])
async def test_evidence_review_refines_search_once_and_preserves_scope(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, unresolved: bool
) -> None:
    catalog = AsyncMock(return_value=[SOURCE])
    monkeypatch.setattr(evidence, "catalog_sources", catalog)
    reviews = 0

    class IdentifiedRuns(BaseCallbackHandler):
        raise_error = True

        def on_chain_start(
            self,
            serialized: dict | None,
            inputs: object,
            *,
            name: str | None = None,
            **kwargs: object,
        ) -> None:
            assert name or serialized, "Trace callbacks require an identifiable graph step"

    def capture(request: httpx.Request) -> httpx.Response:
        nonlocal reviews
        payload = json.loads(request.content)
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            if "evidence_sufficient" in payload["questions"]:
                reviews += 1
                raw["answers"]["evidence_sufficient"]["noul"] = (
                    0.01 if reviews == 1 or unresolved else 0.99
                )
                change_choice(raw, "reasoning_effort", "high")
            return httpx.Response(200, json=raw)
        result = respond(request)
        schema = payload.get("response_format", {}).get("json_schema", {}).get("schema", {})
        if schema.get("title") == "SearchQuery":
            raw = result.json()
            raw["choices"][0]["message"]["content"] = json.dumps(
                {"question": "How are unidentified cash receipts handled?", "keywords": ["receipt"]}
            )
            return httpx.Response(200, json=raw)
        return result

    tracker = UsageTracker()
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(
            STATE, config={"callbacks": [tracker, IdentifiedRuns()]}
        )
    assert reviews == 2 and retrieval.await_count == 2
    assert final["retrieval_attempts"] == 2
    catalog.assert_awaited_once_with("", [], ["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
    assert all(
        call.args[2:] == (["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
        for call in retrieval.await_args_list
    )
    assert retrieval.await_args.args[0] == "How are unidentified cash receipts handled?"
    assert final["reasoning_effort"] == "high"
    assert tracker.input_tokens == 300 and tracker.output_tokens == 120


@pytest.mark.parametrize("phase", ["review", "refine"])
@pytest.mark.parametrize("problem", ["unavailable", "malformed", "budget"])
async def test_retrieval_review_failures_keep_sources_but_stop_on_budget_exhaustion(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, phase: str, problem: str
) -> None:
    monkeypatch.setattr(evidence, "catalog_sources", AsyncMock(return_value=[SOURCE]))

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        review = "evidence_sufficient" in payload.get("questions", {})
        schema = payload.get("response_format", {}).get("json_schema", {}).get("schema", {})
        failing = review if phase == "review" else schema.get("title") == "SearchQuery"
        if failing and problem != "malformed":
            code = 400 if problem == "budget" else 503
            message = "Budget has been exceeded!" if problem == "budget" else "Unavailable"
            return httpx.Response(code, json={"error": {"message": message}})
        result = respond(request)
        if not review and not failing:
            return result
        raw = result.json()
        if failing:
            if review:
                raw["answers"] = {}
            else:
                raw["choices"][0]["message"]["content"] = '{"question":" ","keywords":[]}'
        elif review:
            raw["answers"]["evidence_sufficient"]["noul"] = 0.01
        return httpx.Response(200, json=raw) if review or failing else result

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        if problem == "budget":
            with pytest.raises((httpx.HTTPStatusError, openai.OpenAIError)) as failure:
                await chat_graph.graph.ainvoke(STATE)
            assert llm.is_budget_error(failure.value)
        else:
            final = await chat_graph.graph.ainvoke(STATE)
            assert final["status"] == "completed" and final["sources"] == [SOURCE]
    retrieval.assert_awaited_once()


@pytest.mark.parametrize("unsafe", [False, True])
async def test_memory_intent_defaults_to_read_only_and_respects_guard(
    monkeypatch: pytest.MonkeyPatch, unsafe: bool
) -> None:
    analysis = chat_graph.Analysis(
        in_scope=True,
        unsafe=unsafe,
        language="en",
        intent="memory",
        reasoning_effort="low",
        catalog_topic="",
        question="What do you remember about me?",
        entity_keywords=[],
        theme_keywords=[],
    )
    listing = AsyncMock(return_value=[{"memory": "Prefers concise answers."}])
    monkeypatch.setattr(chat_graph, "analyze_question", AsyncMock(return_value=analysis))
    monkeypatch.setattr(chat_graph.personal_memory, "listing", listing)
    final = await chat_graph.graph.ainvoke({**STATE, "user": {"_id": ObjectId()}})
    assert final["sources"] == []
    if unsafe:
        assert final["status"] == "refused"
        listing.assert_not_awaited()
    else:
        assert final["status"] == "completed"
        assert "Prefers concise answers." in final["answer"]
        listing.assert_awaited_once()


def test_decision_cases_expect_only_what_the_decision_service_decides() -> None:
    cases = json.loads(
        (Path(__file__).parents[3] / "evaluation/decision_cases.json").read_text("utf-8")
    )
    for case in cases["chat"]:
        assert set(case["expected"]) <= set(QUESTIONS), case["id"]


async def test_a_catalog_answer_clears_selected_view_focus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = chat_graph.Analysis(**{**RESPONSES["analyze"], "intent": "catalog"})
    monkeypatch.setattr(chat_graph, "analyze_question", AsyncMock(return_value=analysis))
    monkeypatch.setattr(chat_graph, "get_stream_writer", lambda: lambda _: None)
    state = {**STATE, "visualization_target": str(ObjectId()), "visualization_context": {"id": "x"}}
    result = await chat_graph.analyze(state)
    assert result["visualization_target"] is None and result["visualization_context"] is None
