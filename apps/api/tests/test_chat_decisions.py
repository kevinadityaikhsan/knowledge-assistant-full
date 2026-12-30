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
from knowledge_assistant.chat.analysis import ASKED, EFFORT_LEVELS, QUESTIONS, PreparedQuestion
from knowledge_assistant.clients import llm
from knowledge_assistant.clients.llm import REASKS
from knowledge_assistant.clients.mock_llm import RESPONSES, decision_response, respond
from knowledge_assistant.indexing.page_breaks import TABLE_GOES_ON
from knowledge_assistant.tables import discovery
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
    "chunk_id": "c1",
    "text": "Claims must be submitted within 30 days.",
    "space_id": "finance",
    "relevance": 0.9,
}

CARD = SOURCE | {"summary": "How travel claims are submitted."}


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


def change_score(raw: dict, name: str, level: int, chance: float = 0.99) -> None:
    """Sets a score answer at a level, the rest of its chance spread over the other levels."""
    answer = raw["answers"][name]
    count = len(answer["probabilities"])
    rest = (1 - chance) / (count - 1)
    probabilities = {str(n): chance if n == level else rest for n in range(count)}
    answer.update(
        score=sum(n * p for n, p in enumerate(probabilities.values())), probabilities=probabilities
    )


@pytest.fixture(autouse=True)
def conversation_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discovery, "located", AsyncMock(return_value=[]))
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
    return search


def task(request: httpx.Request, payload: dict) -> str:
    """The alias of a chat request, or the System One task of a decision request."""
    return "decide" if request.url.path.endswith("/systemone") else payload["model"]


def _page(document: str, page: int, relevance: float, **more: object) -> dict:
    at = {"document_id": document, "filename": f"{document}.pdf", "page_start": page}
    text = {"page_end": page, "chunk_id": f"{document}{page}", "text": f"Page {page}."}
    return {**at, **text, "relevance": relevance, **more}


async def test_the_first_pages_that_state_part_of_the_answer_are_shown_before_it_is_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The evidence takes turns between a question's parts, so its order is kept.
    found = [_page("leave", 3, 0.6), _page("leave", 3, 0.9), _page("near", 1, 0.4)]
    sheet = {"worksheet": "Table 1", "cell_range": "A1:C9"}
    found += [_page("pay", 2, 0.95, **sheet), _page("late", 7, 0.8)]
    monkeypatch.setattr(chat_graph, "search", AsyncMock(return_value=found))
    monkeypatch.setattr(chat_graph, "discover", AsyncMock(return_value=([], {})))
    events: list[dict] = []
    monkeypatch.setattr(chat_graph, "get_stream_writer", lambda: events.append)
    state = {"analysis": SimpleNamespace(parts=[], question="Leave?"), "space_ids": ["hr"]}
    assert (await chat_graph.retrieve(state))["sources"] == found
    [searching, reading] = events
    assert searching["data"]["step"] == "searching" and reading["event"] == "reading"
    shown = reading["data"]["citations"]
    assert [(c["document_id"], c["page_start"]) for c in shown] == [("leave", 3), ("pay", 2)]
    assert shown[1]["worksheet"] == "Table 1" and "relevance" not in shown[0]

    events.clear()
    monkeypatch.setattr(chat_graph, "search", AsyncMock(return_value=[_page("near", 1, 0.4)]))
    await chat_graph.retrieve(state)
    assert [event["event"] for event in events] == ["status"]


async def test_accepted_decisions_prepare_only_text_and_preserve_context(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock
) -> None:
    requests = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append({**payload, "model": task(request, payload)})
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            if "intent" in raw["answers"]:
                change_choice(raw, "language", "id")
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
    assert context["history"][0][1] == STATE["history"][0][1]
    schema = requests[1]["response_format"]["json_schema"]["schema"]
    assert schema["properties"].keys() == PreparedQuestion.model_json_schema()["properties"].keys()
    count = len(expected)
    assert tracker.input_tokens == count * 50 and tracker.output_tokens == count * 20
    assert retrieval.await_args.args[1:] == (["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])


@pytest.mark.parametrize("chance", [0.99, 0.5])
@pytest.mark.parametrize("intent", ["documents", "knowledge"])
async def test_only_a_request_for_documents_is_told_the_names_of_its_spaces(
    monkeypatch: pytest.MonkeyPatch, intent: str, chance: float
) -> None:
    requests = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        if task(request, payload) != "decide":
            return respond(request)
        raw = decision_response(payload).json()
        change_choice(raw, "intent", intent, chance)
        raw["answers"]["stands_alone"]["noul"] = 0.1
        return httpx.Response(200, json=raw)

    spaces = {"uk": "Safety - Great Britain", "id": "Safety - Indonesia", "hr": "People"}
    state = {**STATE, "space_ids": ["uk", "id", "deleted"], "space_names": spaces}
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        await analysis.analyze_question(state)
    decided, prepared = requests
    fields = prepared["response_format"]["json_schema"]["schema"]["properties"]
    # An unsure intent is decided again, by the same reply.
    assert ("intent" in fields) == (chance < 0.8)
    if intent == "documents":
        assert fields["spaces"]["items"]["enum"] == ["Safety - Great Britain", "Safety - Indonesia"]
        # The space is named before the topic is written, so it neither joins nor replaces it.
        order = [name for name in fields if name in ("question", "spaces", "topic")]
        assert order == ["question", "spaces", "topic"]
        prepared = prepared["messages"]
    assert "Great Britain" not in json.dumps([decided, prepared])


def test_each_intent_takes_its_own_route() -> None:
    def route(intent: str, in_scope: bool = True) -> str:
        fields = {"intent": intent, "in_scope": in_scope, "unsafe": False}
        return chat_graph.route({"analysis": chat_graph.Analysis.model_construct(**fields)})

    assert route("documents") == "find_documents"
    assert route("knowledge") == "retrieve"
    assert route("memory") == "memory_reply"
    assert route("documents", in_scope=False) == "refuse"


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
        change_score(raw, "reasoning_effort", 2, chance=0.4)
        return httpx.Response(200, json=raw)

    room = {"_id": ObjectId(), "space_ids": ["finance"], "memory": STATE["context_memory"]}
    run = stream.AnswerRun(room, {"_id": ObjectId()}, "A request", None)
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
    # A malformed answer is asked again up to its bound, and a provider's fault fails at once.
    assert calls == ["decide"] * (1 + REASKS if failure == "malformed" else 1)
    assert not retrieval.called


@pytest.mark.parametrize(
    "ambiguous", sorted(set(QUESTIONS) - {"in_scope", "language", "reasoning_effort", "visual"})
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
    assert (
        schema["properties"].keys() == chat_graph.Analysis.model_json_schema()["properties"].keys()
    )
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
            change_score(raw, "reasoning_effort", 0, chance=0.4)
            return httpx.Response(200, json=raw)
        return respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke({**STATE, "effort_override": "high"})
    assert final["reasoning_effort"] == "high"
    assert requests[-1]["reasoning_effort"] == "high"
    schema = requests[1]["response_format"]["json_schema"]["schema"]
    assert schema["properties"].keys() == PreparedQuestion.model_json_schema()["properties"].keys()


@pytest.mark.parametrize(("override", "used"), [(None, "high"), ("medium", "medium")])
async def test_a_drawn_answer_thinks_at_the_effort_jev_scores_unless_the_reader_sets_one(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, override: str | None, used: str
) -> None:
    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            if "reasoning_effort" in raw["answers"]:
                change_score(raw, "reasoning_effort", 2)
            return httpx.Response(200, json=raw)
        return respond(request)

    written = AsyncMock(return_value={"answer": "Drawn.", "sources": []})
    monkeypatch.setattr(chat_graph, "respond", written)
    state = {"visualization_requested": True, "effort_override": override}
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        await chat_graph.graph.ainvoke(
            {**STATE, **state}, context=chat_graph.RunContext(ui={"guide": "Guide"})
        )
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
    summaries = AsyncMock(return_value=[CARD])
    monkeypatch.setattr(analysis, "summaries", summaries)
    retrieval.side_effect = [[{**SOURCE, "relevance": score}] for score in (0.3, second)]
    question = "How are unidentified cash receipts handled?"

    def capture(request: httpx.Request) -> httpx.Response:
        return refined(request, json.dumps({"question": question}))

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(STATE)
    assert retrieval.await_count == 2 and final["status"] == "completed"
    summaries.assert_awaited_once_with(["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
    scope = (["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
    assert all(call.args[1:] == scope for call in retrieval.await_args_list)
    assert retrieval.await_args.args[0] == [question]


async def test_a_failed_rewording_fails_the_answer(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock
) -> None:
    monkeypatch.setattr(analysis, "summaries", AsyncMock(return_value=[CARD]))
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
        topic="",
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


def test_each_decision_set_has_its_size_and_labels_from_its_answers() -> None:
    sets = json.loads(
        (Path(__file__).parents[3] / "evaluation/decision_cases.json").read_text("utf-8")
    )
    named = {"merge", "conflicts", "tables", "proof", "page_breaks", "open_questions"}
    assert set(sets) == set(ASKED) | named
    ids = [case["id"] for name in ASKED for case in sets[name]]
    assert len(ids) == len(set(ids))
    for name, question in ASKED.items():
        answers = {
            "noul": {True, False},
            "choice": set(question["criteria"]),
            "score": set(EFFORT_LEVELS),
        }[question["type"]]
        assert len(sets[name]) == 5, name
        assert {case["expected"] for case in sets[name]} <= answers, name
        if question["type"] == "noul":
            assert {case["expected"] for case in sets[name]} == answers, name
    assert len(sets["merge"]) == 5
    assert len(sets["conflicts"]) == 5
    assert len(sets["tables"]) == 5
    assert len(sets["page_breaks"]) == 5
    assert len(sets["open_questions"]) == 5
    assert {case["kept"] for case in sets["open_questions"]} == {True, False}
    hows = {"text", "apart", *TABLE_GOES_ON["criteria"]}
    assert {case["expected"] for case in sets["page_breaks"]} <= hows
    for case in sets["tables"]:
        titles = [table["title"] for table in case["tables"]]
        assert titles.count(case["expected"]) == 1 and len(titles) == 3
    labels = [{other["contradicts"] for other in case["others"]} for case in sets["conflicts"]]
    assert sorted(labels, key=len) == [{False}, *[{True, False}] * 4]
    # Five cases and up to two free slots, swapped for what the five do not ask.
    assert 5 <= len(sets["proof"]) <= 7
    for case in sets["proof"]:
        assert all(phrase in case["passage"] for phrase in case["proves"] + case["allowed"])
    assert sum(not case["proves"] for case in sets["proof"]) == 1


async def test_a_request_for_documents_clears_selected_view_focus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = chat_graph.Analysis(**{**RESPONSES["analyze"], "intent": "documents"})
    monkeypatch.setattr(chat_graph, "analyze_question", AsyncMock(return_value=analysis))
    monkeypatch.setattr(chat_graph, "get_stream_writer", lambda: lambda _: None)
    state = {**STATE, "visualization_target": str(ObjectId()), "visualization_context": {"id": "x"}}
    result = await chat_graph.analyze(state)
    assert result["visualization_target"] is None and result["visualization_context"] is None
