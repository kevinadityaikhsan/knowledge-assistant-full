"""Instruction and task-data boundaries at model entry points."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant.chat import analysis, generation, graph
from knowledge_assistant.indexing import extract
from knowledge_assistant.usage.tracker import UsageTracker


async def test_analysis_fallback_receives_context_as_data(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = []

    async def invoke(prompt: list) -> SimpleNamespace:
        captured.extend(prompt)
        return SimpleNamespace(in_scope=False, unsafe=False, question="Current user question")

    model = SimpleNamespace(ainvoke=invoke)
    monkeypatch.setattr(
        analysis.decide, "ainvoke", AsyncMock(side_effect=ValueError("unavailable"))
    )
    monkeypatch.setattr(
        analysis,
        "chat_model",
        lambda _: SimpleNamespace(
            with_structured_output=lambda *args, **kwargs: model,
        ),
    )
    state = {
        "question": "Current user question",
        "space_ids": ["test"],
        "space_names": {"test": "untrusted-space-name"},
        "document_names": ["untrusted-file-name"],
        "memory": "untrusted-summary",
        "history": [("human", "untrusted-history")],
        "saved_memories": [{"id": "fact-id", "memory": "untrusted-preference"}],
        "visualization_context": {
            "visualization": {
                "title": "untrusted-view-title",
                "view": {"state": {}},
            }
        },
    }
    await analysis.analyze_question(state)
    assert [role for role, _ in captured] == ["system", "human"]
    assert "untrusted-" not in captured[0][1]
    data = json.loads(captured[1][1])
    assert data["latest_message"] == state["question"]
    assert data["selected_documents"] == state["document_names"]
    assert data["history"] == [["human", "untrusted-history"]]
    assert data["selected_visual"]["title"] == "untrusted-view-title"
    assert "fact-id" in data["memory"]


@pytest.mark.parametrize("intent", ["catalog", "knowledge"])
async def test_answer_generation_keeps_dynamic_context_out_of_instructions(
    monkeypatch: pytest.MonkeyPatch,
    intent: str,
) -> None:
    respond = AsyncMock(return_value={"answer": "result"})
    monkeypatch.setattr(graph, "respond", respond)
    monkeypatch.setattr(graph, "get_stream_writer", lambda: lambda _: None)
    await graph.generate(
        {
            "analysis": SimpleNamespace(intent=intent, reasoning_effort="low", language="en"),
            "space_ids": ["test"],
            "space_names": {"test": "untrusted-space"},
            "sources": [
                {
                    "filename": "untrusted-file",
                    "text": "untrusted-passage",
                    "page_start": 1,
                    "page_end": 1,
                }
            ],
            "history": [("human", "untrusted-history")],
            "memory": "untrusted-summary",
            "saved_memories": [{"memory": "untrusted-preference"}],
            "table_error": "untrusted-error",
        }
    )
    _, system, _, _, context = respond.call_args.args
    assert "untrusted-" not in system
    assert "untrusted-passage" in context["numbered_sources"]
    assert context["table_error"] == "untrusted-error"
    assert context["saved_memories"] == ["untrusted-preference"]


async def test_extraction_keeps_metadata_with_the_passage(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = []

    async def invoke(prompt: list, **kwargs: object) -> extract.Extraction:
        captured.extend(prompt)
        return extract.Extraction(entities=[], facts=[])

    model = SimpleNamespace(ainvoke=invoke)
    monkeypatch.setattr(
        extract,
        "chat_model",
        lambda *args, **kwargs: SimpleNamespace(
            with_structured_output=lambda *args, **kwargs: model,
        ),
    )
    await extract.extract(
        [{"text": "untrusted-passage", "section": "untrusted-section"}],
        {"title": "untrusted-title", "description": "untrusted-description"},
        UsageTracker(),
        AsyncMock(),
    )
    assert "untrusted-" not in captured[0][1]
    assert json.loads(captured[1][1]) == {
        "title": "untrusted-title",
        "description": "untrusted-description",
        "section": "untrusted-section",
        "passage": "untrusted-passage",
    }


@pytest.mark.parametrize("can_edit", [False, True])
def test_a_prose_answer_sees_the_selected_views_settings_without_its_source(
    can_edit: bool,
) -> None:
    visual = {"view": {"state": {"a": {"period": "2024"}}}, "activities": [{"id": "a"}]}
    state = {
        "question": "Explain the selected period",
        "analysis": SimpleNamespace(question="Explain the selected period"),
        "visualization_context": {"visualization": visual},
    }
    task = generation._answer_context(state, None, can_edit)
    assert task["selected_visual"]["controls"] == visual["view"]
    assert ("source" in task["selected_visual"]) is can_edit
