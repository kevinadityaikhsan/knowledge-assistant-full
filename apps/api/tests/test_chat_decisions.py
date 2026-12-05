"""Chat routing, question preparation, fallbacks, and semantic refusals."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import openai
import pytest
from bson import ObjectId

from knowledge_assistant.chat import analysis, stream
from knowledge_assistant.chat import graph as chat_graph
from knowledge_assistant.chat.analysis import QUESTIONS, PreparedQuestion, in_set_language
from knowledge_assistant.clients import llm
from knowledge_assistant.clients.mock_llm import RESPONSES, decision_response, respond
from knowledge_assistant.tables import discovery as table_agent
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

VISUAL = {
    "id": str(ObjectId()),
    "root_id": str(ObjectId()),
    "visualization": {"title": "Claims by month", "activities": []},
    "sources": [],
}

SOURCE = {
    "document_id": "d1",
    "filename": "Travel Policy.pdf",
    "page_start": 1,
    "page_end": 1,
    "text": "Claims must be submitted within 30 days.",
    "space_id": "finance",
    "relevance": 0.9,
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
    expected = ["decide", "analyze", "chat"]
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
        assert retrieval.await_args.args[1:] == (["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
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
    run = stream.AnswerRun(room, {"_id": ObjectId(), "answer_language": "auto"}, "A request", None)
    run.visualization_requested = True
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        events = [event async for event in run.graph_events()]
    assert run.status == "refused" and run.guarded is unsafe
    assert run.language == "id" and any("tentang dokumen" in json.dumps(event) for event in events)
    assert calls == ["decide"] and not retrieval.called
    assert run.tracker.input_tokens == 50


@pytest.mark.parametrize("failure", ["malformed", "unavailable"])
async def test_an_answer_fails_when_its_decisions_do(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, failure: str
) -> None:
    calls = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(task(request, payload))
        if failure == "unavailable":
            return httpx.Response(503, json={"error": "Unavailable"})
        return httpx.Response(200, json={**decision_response(payload).json(), "answers": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        with pytest.raises((httpx.HTTPStatusError, ValueError)):
            await chat_graph.graph.ainvoke(STATE)
    assert calls == ["decide"] * 3 and not retrieval.called


@pytest.mark.parametrize(
    "ambiguous",
    sorted(
        set(QUESTIONS) - {"in_scope", "language", "asked_language", "reasoning_effort", "visual"}
    ),
)
async def test_uncertain_decisions_use_full_luna_analysis(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, ambiguous: str
) -> None:
    requests = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append({**payload, "model": task(request, payload)})
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            if ambiguous in {"in_scope", "unsafe", "follows_visual"}:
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
        # Whether a message follows a visual is uncertain only when the chat has one.
        state = (
            {**STATE, "visualization_context": VISUAL} if ambiguous == "follows_visual" else STATE
        )
        final = await chat_graph.graph.ainvoke(state, config={"callbacks": [tracker]})
    assert final["status"] == "completed"
    schema = requests[1]["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == set(chat_graph.Analysis.model_fields)
    assert "unsafe" in schema["required"]
    assert tracker.input_tokens == 150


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


@pytest.mark.parametrize(("override", "used"), [(None, "medium"), ("high", "high")])
async def test_a_drawn_answer_thinks_at_most_at_medium_unless_the_user_asks_for_more(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, override: str | None, used: str
) -> None:
    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            if "reasoning_effort" in raw["answers"]:
                change_choice(raw, "reasoning_effort", "high")
            return httpx.Response(200, json=raw)
        return respond(request)

    written = AsyncMock(return_value={"answer": "Drawn.", "sources": []})
    monkeypatch.setattr(chat_graph, "respond", written)
    state = {"ui_available": True, "visualization_requested": True, "effort_override": override}
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        await chat_graph.graph.ainvoke({**STATE, **state})
    assert written.await_args.args[2] == used


async def test_a_complete_question_is_searched_as_written_without_a_rewrite(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock
) -> None:
    calls = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(task(request, payload))
        if calls[-1] == "decide":
            raw = decision_response(payload).json()
            raw["answers"]["stands_alone"]["noul"] = 0.9
            return httpx.Response(200, json=raw)
        return respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        await chat_graph.graph.ainvoke(STATE)
    assert calls == ["decide", "chat"]
    assert retrieval.await_args.args[0] == [STATE["question"]]


def refined(request: httpx.Request, content: str) -> httpx.Response:
    """The mock reply, with `content` for a request that rewords the search."""
    result = respond(request)
    payload = json.loads(request.content)
    schema = payload.get("response_format", {}).get("json_schema", {}).get("schema", {})
    if schema.get("title") != "SearchQuery":
        return result
    raw = result.json()
    raw["choices"][0]["message"]["content"] = content
    return httpx.Response(200, json=raw)


@pytest.mark.parametrize("second", [0.9, 0.1])
async def test_a_search_without_relevant_passages_is_reworded_once_in_the_same_scope(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, second: float
) -> None:
    catalog = AsyncMock(return_value=[SOURCE])
    monkeypatch.setattr(analysis, "catalog_sources", catalog)
    retrieval.side_effect = [[{**SOURCE, "relevance": score}] for score in (0.3, second)]
    question = "How are unidentified cash receipts handled?"

    def capture(request: httpx.Request) -> httpx.Response:
        return refined(request, json.dumps({"question": question}))

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(STATE)
    assert retrieval.await_count == 2 and final["status"] == "completed"
    catalog.assert_awaited_once_with("", ["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
    scope = (["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
    assert all(call.args[1:] == scope for call in retrieval.await_args_list)
    assert retrieval.await_args.args[0] == [question]


async def test_a_failed_rewording_fails_the_answer(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock
) -> None:
    monkeypatch.setattr(analysis, "catalog_sources", AsyncMock(return_value=[SOURCE]))
    retrieval.return_value = [{**SOURCE, "relevance": 0.3}]

    def capture(request: httpx.Request) -> httpx.Response:
        if b"SearchQuery" in request.content:
            return httpx.Response(503, json={"error": {"message": "Unavailable"}})
        return respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        with pytest.raises(openai.OpenAIError):
            await chat_graph.graph.ainvoke(STATE)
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


@pytest.mark.parametrize(
    ("setting", "judged", "asked", "answered"),
    [
        # A reader set to Indonesian who pastes an English sentence is answered in Indonesian.
        ("id", "en", "none", "id"),
        ("en", "id", "none", "en"),
        # Asking for a language in the message wins over the setting for that answer.
        ("id", "id", "en", "en"),
        # Automatic answers in the language judged from the question.
        ("auto", "id", "none", "id"),
        ("auto", "en", "id", "id"),
    ],
)
def test_the_answer_language_is_the_one_asked_for_then_the_set_one_then_the_judged_one(
    setting: str, judged: str, asked: str, answered: str
) -> None:
    decided = chat_graph.Analysis(
        in_scope=True,
        language=judged,
        asked_language=asked,
        intent="knowledge",
        reasoning_effort="low",
        unsafe=False,
        catalog_topic="",
        question="Q",
    )
    assert in_set_language(decided, {"language_setting": setting}).language == answered
