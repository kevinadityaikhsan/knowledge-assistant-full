"""Chat routing, question preparation, fallbacks, and semantic refusals."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import openai
import pytest
from bson import ObjectId
from langchain_core.callbacks import BaseCallbackHandler

from knowledge_assistant.chat import evidence, generation, stream
from knowledge_assistant.chat import graph as chat_graph
from knowledge_assistant.chat.analysis import QUESTIONS, PreparedQuestion
from knowledge_assistant.clients import llm
from knowledge_assistant.clients.mock_llm import RESPONSES, decision_response, respond
from knowledge_assistant.decisions import DecisionResult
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
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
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
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(
            {
                **STATE,
                "question": "Compare the reimbursement rules",
                "visualization_requested": manual,
            }
        )
    assert final["analysis"].visualization_action == "create"
    assert final["reasoning_effort"] == "low"
    assert [item["model"] for item in requests] == ["decide", "analyze", "decide", "chat"]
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
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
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
    # Continuation and table data have their own thresholds and never require full analysis.
    [
        *[key for key in QUESTIONS if key not in {"continues_visualization", "table_data"}],
        "malformed",
        "unavailable",
    ],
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
                if ambiguous == "visualization_effort":
                    change_choice(raw, "visualization_action", "create")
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


@pytest.mark.parametrize("text_effort,visual_effort", [("low", "high"), ("high", "low")])
async def test_visual_authoring_uses_its_own_evidence_reviewed_effort(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, text_effort: str, visual_effort: str
) -> None:
    requests = []
    monkeypatch.setattr(generation, "guidance", AsyncMock(return_value="Design guidance"))

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            change_choice(raw, "visualization_action", "create")
            change_choice(raw, "reasoning_effort", text_effort)
            change_choice(raw, "visualization_effort", visual_effort)
            return httpx.Response(200, json=raw)
        return respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(
            {
                **STATE,
                "question": "Explain this process",
                "ui_available": True,
            }
        )
    assert final["analysis"].reasoning_effort == text_effort
    assert final["analysis"].visualization_effort == visual_effort
    assert final["reasoning_effort"] == requests[-1]["reasoning_effort"] == visual_effort


@pytest.mark.parametrize("problem", [None, "unavailable", "malformed", "budget"])
async def test_new_visual_intent_resolves_uncertain_effort_with_its_own_analysis(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, problem: str | None
) -> None:
    requests = []
    monkeypatch.setattr(generation, "guidance", AsyncMock(return_value="Design guidance"))

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        if "evidence_sufficient" in payload.get("questions", {}):
            raw = decision_response(payload).json()
            change_choice(raw, "visualization_action", "create")
            change_choice(raw, "visualization_effort", "medium", confidence=0.1)
            return httpx.Response(200, json=raw)
        schema = payload.get("response_format", {}).get("json_schema", {}).get("schema", {})
        if schema.get("title") == "VisualEffort":
            if problem in {"unavailable", "budget"}:
                return httpx.Response(
                    400 if problem == "budget" else 503,
                    json={
                        "error": {
                            "message": "Budget has been exceeded!"
                            if problem == "budget"
                            else "Unavailable"
                        }
                    },
                )
            result = respond(request).json()
            result["choices"][0]["message"]["content"] = json.dumps(
                {"visualization_effort": "invalid" if problem == "malformed" else "medium"}
            )
            return httpx.Response(200, json=result)
        return respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        state = {
            **STATE,
            "ui_available": True,
        }
        if problem == "budget":
            with pytest.raises(openai.OpenAIError) as failure:
                await chat_graph.graph.ainvoke(state)
            assert llm.is_budget_error(failure.value)
        else:
            final = await chat_graph.graph.ainvoke(state)
            assert final["analysis"].reasoning_effort == "low"
            assert final["reasoning_effort"] == ("high" if problem else "medium")
    assert (
        sum(
            item.get("response_format", {}).get("json_schema", {}).get("schema", {}).get("title")
            == "VisualEffort"
            for item in requests
        )
        == 1
    )


@pytest.mark.parametrize("boundary", ["evidence", "tools", "override", "retry", "table"])
async def test_visual_effort_analysis_only_runs_when_its_decision_will_be_used(
    monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    raw = decision_response({"state": {}, "questions": evidence.REVIEW_QUESTIONS}).json()
    # A table answer authors no interface, so it needs no visual effort.
    change_choice(raw, "visualization_action", "table" if boundary == "table" else "create")
    change_choice(raw, "visualization_effort", "medium", confidence=0.1)
    if boundary == "retry":
        raw["answers"]["evidence_sufficient"]["noul"] = 0.01
    monkeypatch.setattr(
        evidence.decide, "ainvoke", AsyncMock(return_value=DecisionResult.model_validate(raw))
    )
    fallback = AsyncMock(return_value="high")
    monkeypatch.setattr(evidence, "visual_effort", fallback)
    await evidence.review_evidence(
        {
            **STATE,
            "analysis": chat_graph.Analysis(**RESPONSES["analyze"]),
            "sources": [] if boundary == "evidence" else [SOURCE],
            "ui_available": boundary != "tools",
            "effort_override": "medium" if boundary == "override" else None,
        }
    )
    fallback.assert_not_awaited()


async def test_selected_visual_does_not_turn_a_new_question_into_an_edit(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock
) -> None:
    context = {
        "id": "prior-answer",
        "sources": [{**SOURCE, "text": "The previous chart's facts."}],
        "visualization": {"title": "Revenue comparison", "view": {}, "activities": [{}]},
    }
    monkeypatch.setattr(stream.visuals, "context", AsyncMock(return_value=context))
    monkeypatch.setattr(stream.personal_memory, "recall", AsyncMock(return_value=[]))
    room = {"_id": ObjectId(), "space_ids": ["finance"], "memory": STATE["context_memory"]}
    user = {"_id": ObjectId(), "password_hash": "private-hash", "email": "private@example.test"}
    original_stream = stream.graph.astream

    async def checked_stream(state: dict, **kwargs: object) -> AsyncIterator[tuple[str, dict]]:
        assert state["user"] == {"_id": user["_id"]}
        async for event in original_stream(state, **kwargs):
            yield event

    monkeypatch.setattr(stream.graph, "astream", checked_stream)
    run = stream.AnswerRun(room, user, STATE["question"], None)
    run.visualization_target = context["id"]
    run.visualization_context = context
    _ = [event async for event in run.graph_events()]
    assert run.visualization_target is None
    assert run.visualization_context is None
    retrieval.assert_awaited_once()


@pytest.mark.parametrize("continuation", [0.99, 0.5])
async def test_subject_follow_up_keeps_explicit_visual_focus_through_evidence_review(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, continuation: float
) -> None:
    context = {
        "id": "selected-answer",
        "sources": [SOURCE],
        "visualization": {"title": "Two classes of fixed assets", "view": {}, "activities": []},
    }
    monkeypatch.setitem(
        RESPONSES,
        "analyze",
        {
            **RESPONSES["analyze"],
            "continues_visualization": True,
            "visualization_data_change": True,
        },
    )
    requests = []

    def capture(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        if task(request, payload) == "decide":
            raw = decision_response(payload).json()
            if "continues_visualization" in raw["answers"]:
                raw["answers"]["continues_visualization"]["noul"] = continuation
            return httpx.Response(200, json=raw)
        return respond(request)

    retrieval.return_value = [{**SOURCE, "text": "x" * 1800 + "Useful life: limited or unlimited."}]
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        monkeypatch.setattr("knowledge_assistant.decisions.http_client", lambda _: client)
        final = await chat_graph.graph.ainvoke(
            {
                **STATE,
                "question": "What about their useful lives?",
                "visualization_target": context["id"],
                "visualization_context": context,
            }
        )
    assert final["analysis"].visualization_action == "edit"
    assert final["visualization_target"] == context["id"]
    assert final["visualization_context"] == context
    retrieval.assert_awaited_once()
    review = next(item for item in requests if "evidence_sufficient" in item.get("questions", {}))
    assert review["state"]["excerpts"][0]["text"].endswith("Useful life: limited or unlimited.")


@pytest.mark.parametrize("unresolved", [False, True])
@pytest.mark.parametrize("editing", [False, True])
async def test_evidence_review_refines_search_once_and_preserves_scope(
    monkeypatch: pytest.MonkeyPatch, retrieval: AsyncMock, unresolved: bool, editing: bool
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
            if editing:
                change_choice(raw, "visualization_action", "edit")
            if "evidence_sufficient" in payload["questions"]:
                reviews += 1
                raw["answers"]["evidence_sufficient"]["noul"] = (
                    0.01 if reviews == 1 or unresolved else 0.99
                )
                change_choice(raw, "visualization_action", "edit" if editing else "create")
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
        context = {
            "id": "prior-answer",
            "sources": [SOURCE],
            "visualization": {"title": "Prior view", "view": {}, "activities": [{}]},
        }
        state = {**STATE, "visualization_target": context["id"], "visualization_context": context}
        final = await chat_graph.graph.ainvoke(
            state if editing else STATE, config={"callbacks": [tracker, IdentifiedRuns()]}
        )
    assert reviews == 2 and retrieval.await_count == (1 if editing else 2)
    assert final["retrieval_attempts"] == 2
    catalog.assert_awaited_once_with("", [], ["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
    assert all(
        call.args[2:] == (["finance"], ["aaaaaaaaaaaaaaaaaaaaaaaa"])
        for call in retrieval.await_args_list
    )
    assert retrieval.await_args.args[0] == "How are unidentified cash receipts handled?"
    assert final["analysis"].visualization_action == ("edit" if editing else "create")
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
        visualization_effort="low",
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


async def test_an_edit_without_a_saved_view_creates_one(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = decision_response({"state": {}, "questions": evidence.REVIEW_QUESTIONS}).json()
    change_choice(raw, "visualization_action", "edit", confidence=0.1)
    monkeypatch.setattr(
        evidence.decide, "ainvoke", AsyncMock(return_value=DecisionResult.model_validate(raw))
    )
    analysis = chat_graph.Analysis(**{**RESPONSES["analyze"], "visualization_action": "edit"})
    result = await evidence.review_evidence(
        {**STATE, "analysis": analysis, "sources": [SOURCE], "visualization_target": None}
    )
    assert result["analysis"].visualization_action == "create"


def test_decision_cases_expect_only_what_the_decision_service_decides() -> None:
    # The memory action and the prepared question come from the later prepare step.
    cases = json.loads(
        (Path(__file__).parents[3] / "evaluation/decision_cases.json").read_text("utf-8")
    )
    for case in cases["chat"]:
        assert set(case["expected"]) <= set(QUESTIONS), case["id"]


async def test_a_catalog_answer_never_edits_the_selected_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = chat_graph.Analysis(
        **{**RESPONSES["analyze"], "intent": "catalog", "visualization_action": "edit"}
    )
    monkeypatch.setattr(chat_graph, "analyze_question", AsyncMock(return_value=analysis))
    monkeypatch.setattr(chat_graph, "get_stream_writer", lambda: lambda _: None)
    state = {**STATE, "visualization_target": str(ObjectId()), "visualization_context": {"id": "x"}}
    result = await chat_graph.analyze(state)
    assert result["analysis"].visualization_action == "create"
    assert result["visualization_target"] is None and result["visualization_context"] is None


@pytest.mark.parametrize(("probability", "runs"), [(0.31, True), (0.29, False)])
async def test_the_table_step_runs_when_figures_may_be_needed(
    monkeypatch: pytest.MonkeyPatch, probability: float, runs: bool
) -> None:
    from knowledge_assistant.chat.analysis import decision_analysis
    from knowledge_assistant.decisions import DecisionResult

    raw = decision_response({"state": {}, "questions": QUESTIONS}).json()
    raw["answers"]["table_data"]["noul"] = probability
    state = {"question": "How many enrolments were there?"}
    analysis = decision_analysis(DecisionResult.model_validate(raw), state)
    assert analysis is not None and analysis.table_data is runs
    enrich = AsyncMock(return_value=([], None, {}))
    monkeypatch.setattr(chat_graph, "enrich", enrich)
    await chat_graph.table_reasoning({"analysis": analysis, "sources": []})
    assert enrich.await_count == runs


@pytest.mark.parametrize(
    ("probabilities", "choice", "expected"),
    [
        ({"none": 0.01, "table": 0.28, "create": 0.71, "edit": 0.0}, "create", "create"),
        ({"none": 0.02, "table": 0.62, "create": 0.36, "edit": 0.0}, "table", "table"),
        ({"none": 0.30, "table": 0.20, "create": 0.50, "edit": 0.0}, "create", "none"),
    ],
)
async def test_a_split_visual_review_overrides_prose_only_when_prose_is_ruled_out(
    monkeypatch: pytest.MonkeyPatch,
    probabilities: dict[str, float],
    choice: str,
    expected: str,
) -> None:
    raw = decision_response({"state": {}, "questions": evidence.REVIEW_QUESTIONS}).json()
    count = len(probabilities)
    raw["answers"]["visualization_action"] = {
        "type": "choice",
        "choice": choice,
        "probabilities": probabilities,
        "confidence": round((probabilities[choice] - 1 / count) / (1 - 1 / count), 2),
    }
    monkeypatch.setattr(
        evidence.decide, "ainvoke", AsyncMock(return_value=DecisionResult.model_validate(raw))
    )
    analysis = chat_graph.Analysis(**{**RESPONSES["analyze"], "visualization_action": "none"})
    result = await evidence.review_evidence(
        {**STATE, "analysis": analysis, "sources": [SOURCE], "ui_available": True}
    )
    assert result["analysis"].visualization_action == expected
    assert result["evidence_supported"] is True


@pytest.mark.parametrize(("supported", "kept"), [(0.01, False), (0.29, False), (0.30, True)])
async def test_evidence_review_records_whether_evidence_is_supported(
    monkeypatch: pytest.MonkeyPatch, supported: float, kept: bool
) -> None:
    raw = decision_response({"state": {}, "questions": evidence.REVIEW_QUESTIONS}).json()
    raw["answers"]["evidence_sufficient"]["noul"] = supported
    monkeypatch.setattr(
        evidence.decide, "ainvoke", AsyncMock(return_value=DecisionResult.model_validate(raw))
    )
    analysis = chat_graph.Analysis(**RESPONSES["analyze"])
    result = await evidence.review_evidence({**STATE, "analysis": analysis, "sources": [SOURCE]})
    assert result["evidence_supported"] is kept
