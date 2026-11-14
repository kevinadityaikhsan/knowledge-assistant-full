"""Chat routing, question preparation, fallbacks, and semantic refusals."""

import json
from unittest.mock import AsyncMock

import httpx
import pytest
from bson import ObjectId

from knowledge_assistant.chat import graph as chat_graph
from knowledge_assistant.chat import stream
from knowledge_assistant.chat.analysis import QUESTIONS, PreparedQuestion
from knowledge_assistant.clients import llm
from knowledge_assistant.clients.mock_llm import RESPONSES, decision_response, respond
from knowledge_assistant.usage.tracker import UsageTracker

STATE = {
    "chatroom_id": str(ObjectId()),
    "context_memory": {"summary": "", "through": None, "through_id": None},
    "question": "What is the deadline for this form?",
    "space_ids": ["finance"],
    "memory": "The user is a Grade M2 manager.",
    "history": [("human", "I use the EC-01 expense form.")],
    "document_names": ["Travel Policy.pdf"],
    "document_ids": ["doc-1"],
}


async def test_visual_data_requests_inspect_content_despite_a_catalog_decision(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock
) -> None:
    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            change_choice(raw, "intent", "catalog")
            change_choice(raw, "visualization_action", "create")
            return httpx.Response(200, json=raw)
        return respond(request)

    monkeypatch.setitem(
        RESPONSES, "analyze", {**RESPONSES["analyze"], "visualization_action": "create"}
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "_http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.clients.decisions._http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(
            {**STATE, "question": "Any data suitable for a line chart?"}
        )
    assert final["analysis"].intent == "knowledge" and final["status"] == "completed"
    retrieval.assert_awaited_once()
    chat_graph.catalog_sources.assert_not_awaited()


@pytest.mark.parametrize("manual", [False, True])
async def test_jev_visual_intent_and_manual_request_reach_generation(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, manual: bool
) -> None:
    requests = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append({**payload, "model": task(request, payload)})
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            change_choice(raw, "visualization_action", "none" if manual else "create")
            return httpx.Response(200, json=raw)
        return respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "_http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.clients.decisions._http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(
            {
                **STATE,
                "question": "Compare the reimbursement rules",
                "visualization_requested": manual,
            }
        )
    assert final["analysis"].visualization_action == "create"
    assert final["reasoning_effort"] == "medium"
    assert [item["model"] for item in requests] == ["decide", "analyze", "chat"]
    assert requests[0]["state"]["visualization_requested"] is manual
    assert (
        "visualization_action"
        not in requests[1]["response_format"]["json_schema"]["schema"]["properties"]
    )


async def test_visual_catalog_uses_metadata_when_full_analysis_confirms_discovery(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock
) -> None:
    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            change_choice(raw, "intent", "catalog")
            change_choice(raw, "visualization_action", "create")
            return httpx.Response(200, json=raw)
        return respond(request)

    monkeypatch.setitem(
        RESPONSES,
        "analyze",
        {**RESPONSES["analyze"], "intent": "catalog", "visualization_action": "create"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "_http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.clients.decisions._http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke({**STATE, "question": "Compare the files available"})
    assert final["analysis"].intent == "catalog"
    retrieval.assert_not_awaited()
    chat_graph.catalog_sources.assert_awaited_once()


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
            change_choice(raw, "language", "id")
            change_choice(raw, "intent", intent)
            return httpx.Response(200, json=raw)
        return respond(request)

    tracker = UsageTracker()
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "_http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.clients.decisions._http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(STATE, config={"callbacks": [tracker]})
    assert final["status"] == "completed" and final["analysis"].language == "id"
    assert [r["model"] for r in requests] == ["decide", "analyze", "chat"]
    context = requests[0]["state"]
    assert context["memory"] == STATE["memory"]
    assert context["selected_documents"] == STATE["document_names"]
    assert context["enabled_spaces"] == "Finance"
    assert context["history"][0][1] == STATE["history"][0][1]
    schema = requests[1]["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == set(PreparedQuestion.model_fields)
    assert tracker.input_tokens == 150 and tracker.output_tokens == 60
    if intent == "knowledge":
        assert retrieval.await_args.args[2:] == (["finance"], ["doc-1"])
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
        monkeypatch.setattr("knowledge_assistant.clients.decisions._http_client", lambda _: client)
        events = [event async for event in run.graph_events()]
    assert run.status == "refused" and run.guarded is unsafe
    assert run.language == "id" and any("Saya" in json.dumps(event) for event in events)
    assert calls == ["decide"] and not retrieval.called
    assert run.tracker.input_tokens == 50


@pytest.mark.parametrize("ambiguous", [*QUESTIONS, "malformed", "unavailable"])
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
        monkeypatch.setattr(llm, "_http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.clients.decisions._http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(STATE, config={"callbacks": [tracker]})
    assert final["status"] == "completed"
    schema = requests[1]["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == set(chat_graph.Analysis.model_fields)
    assert "unsafe" in schema["required"]
    assert tracker.input_tokens == (100 if ambiguous == "unavailable" else 150)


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
        monkeypatch.setattr(llm, "_http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.clients.decisions._http_client", lambda _: client)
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
        monkeypatch.setattr(llm, "_http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.clients.decisions._http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke({**STATE, "effort_override": "high"})
    assert final["reasoning_effort"] == "high"
    assert requests[-1]["reasoning_effort"] == "high"
    assert set(requests[1]["response_format"]["json_schema"]["schema"]["properties"]) == set(
        PreparedQuestion.model_fields
    )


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
