"""Sandboxed diagram authoring inside the unified loop and bounded UI snapshots."""

import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Self
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessageChunk

from knowledge_assistant.chat import generation
from knowledge_assistant.visualizations import diagrams, matrix
from knowledge_assistant.visualizations.models import UI_TOOL, ControlState, UiCode


@pytest.mark.parametrize("override", [None, "low"])
async def test_diagram_tool_builds_verified_snapshot_with_prose(
    monkeypatch: pytest.MonkeyPatch,
    override: str | None,
) -> None:
    code = {
        "initialHeight": 320,
        "css": "body{color:var(--color-text-primary)}",
        "html": "<head></head><body><p>Approval flow [1]</p></body>",
        "jsFunctions": "",
        "jsExpressions": ["document.body.dataset.ready='yes'"],
    }
    calls = []
    replies = iter(
        [
            AIMessageChunk(
                content="",
                tool_calls=[{"name": "generateSandboxedUi", "id": "call-ui", "args": code}],
            ),
            AIMessageChunk(content="Approval requires manager sign-off [1]."),
        ]
    )

    class Model:
        def bind_tools(self, tools: list, **options: object) -> Self:
            calls.append((tools, options))
            return self

        def bind(self, **options: object) -> Self:
            calls.append(([], options))
            return self

        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            calls.append(list(prompt))
            yield next(replies)

    model = Mock()

    def create_model(*args: object, **kwargs: object) -> Model:
        model(**kwargs)
        return Model()

    monkeypatch.setattr(generation, "chat_model", create_model)
    monkeypatch.setattr(generation.diagrams, "guidance", AsyncMock(return_value="Design guidance"))
    state = {
        "question": "Draw approval process",
        "analysis": SimpleNamespace(
            intent="knowledge", question="Draw approval process", reasoning_effort="medium"
        ),
        "effort_override": override,
        "sources": [{"text": "Approval requires manager sign-off."}],
        "ui_available": True,
    }
    events = []
    result = await generation.respond(
        state,
        "Answer from the supplied evidence.",
        override or "medium",
        events.append,
        {"numbered_sources": "Numbered source [1]: Approval requires manager sign-off."},
    )
    assert calls[0][0] == [matrix.TOOL, UI_TOOL]
    system_msg, human_msg = calls[1]
    assert "Approval requires manager sign-off" not in system_msg.content
    assert (
        json.loads(human_msg.content)["numbered_sources"]
        == "Numbered source [1]: Approval requires manager sign-off."
    )
    assert "## Runtime and output" in system_msg.content
    assert model.call_args.kwargs["reasoning_effort"] == (override or "medium")
    assert result["reasoning_effort"] == (override or "medium")
    assert result["visualization"]["activities"][0]["id"] == "call-ui-activity"
    assert result["visualization"]["activities"][0]["activityType"] == "open-generative-ui"
    assert result["answer"].startswith("Approval requires")


async def test_unavailable_design_guidance_still_offers_the_clause_matrix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bound: list = []

    class Model:
        def bind_tools(self, tools: list, **_: object) -> Self:
            bound.extend(tools)
            return self

        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            yield AIMessageChunk(content="Revenue is 12 USD [1].")

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model())

    def unavailable(*args: object, **kwargs: object) -> None:
        raise RuntimeError("Unavailable")

    monkeypatch.setattr(diagrams, "_guidance", None)
    monkeypatch.setattr(diagrams, "_failed_at", -diagrams.RETRY_SECONDS)
    monkeypatch.setattr(diagrams, "streamable_http_client", unavailable)
    state = {
        "question": "Visualize revenue",
        "analysis": SimpleNamespace(intent="knowledge", question="Revenue"),
        "sources": [{"text": "Revenue is 12 USD."}],
        "ui_available": True,
    }
    result = await generation.respond(state, "Source [1].", "medium", lambda _: None)
    assert bound == [matrix.TOOL]
    assert result["status"] == "completed" and result["visualization"] is None
    assert result["answer"] == "Revenue is 12 USD [1]."


@pytest.mark.parametrize(
    "intent,sources", [("catalog", [{"text": "Revenue: 12"}]), ("knowledge", [])]
)
async def test_catalog_and_missing_evidence_never_bind_visual_tools(
    monkeypatch: pytest.MonkeyPatch, intent: str, sources: list[dict]
) -> None:
    guidance = AsyncMock()
    monkeypatch.setattr(generation.diagrams, "guidance", guidance)

    class Model:
        def bind_tools(self, *args: object, **kwargs: object) -> Self:
            raise AssertionError("No tools expected")

        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            yield AIMessageChunk(content="No visual built.")

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model())
    state = {
        "question": "Compare revenue",
        "analysis": SimpleNamespace(intent=intent, question="Revenue"),
        "sources": sources,
        "ui_available": True,
        "visualization_requested": True,
    }
    result = await generation.respond(state, "Current excerpts", "medium", lambda _: None)
    assert result["visualization"] is None and result["status"] == "completed"
    guidance.assert_not_awaited()


async def test_model_cannot_invoke_unbound_tool() -> None:
    class Model:
        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            yield AIMessageChunk(
                content="",
                tool_calls=[{"name": "generateSandboxedUi", "id": "call", "args": {}}],
            )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(generation, "chat_model", lambda *_, **__: Model())
        events = []
        with pytest.raises(ValueError, match="unavailable tool"):
            await generation.respond(
                {
                    "analysis": SimpleNamespace(intent="knowledge", question="Unknown"),
                    "question": "Unknown",
                    "sources": [],
                    "visualization_requested": True,
                },
                "No evidence",
                "medium",
                events.append,
            )
    assert all(item["event"] == "status" for item in events)


@pytest.mark.parametrize(
    "state",
    [{"__proto__": "x"}, {"count": float("inf")}, {"count": {"nested": 1}}, {"text": "x" * 8001}],
)
def test_control_state_rejects_unsafe_or_unbounded_values(state: dict) -> None:
    with pytest.raises(ValueError):
        ControlState(state=state)


def test_ui_snapshot_bounds_do_not_choose_a_visual_family() -> None:
    code = UiCode(html="<head></head><body><svg aria-label='Procedure'></svg></body>")
    assert code.html.startswith("<head>")
    with pytest.raises(ValueError):
        UiCode(html="x" * 80001)


async def test_failed_design_guidance_is_not_fetched_again_by_every_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[int] = []

    def unavailable(*args: object, **kwargs: object) -> None:
        attempts.append(1)
        raise RuntimeError("Unavailable")

    monkeypatch.setattr(diagrams, "_guidance", None)
    monkeypatch.setattr(diagrams, "_failed_at", -diagrams.RETRY_SECONDS)
    monkeypatch.setattr(diagrams, "streamable_http_client", unavailable)
    assert await diagrams.guidance() == "" and await diagrams.guidance() == ""
    assert attempts == [1]


def test_the_interactive_answer_tool_is_the_validated_contract_in_streaming_order() -> None:
    schema = UI_TOOL["parameters"]
    assert list(schema["properties"]) == [
        "initialHeight",
        "placeholderMessages",
        "css",
        "html",
        "jsFunctions",
        "jsExpressions",
    ]
    assert schema["additionalProperties"] is False and schema["required"] == ["html"]


def test_a_diagram_loads_the_libraries_its_code_uses() -> None:
    def html(**code: str) -> str:
        call = {"id": "c", "name": "generateSandboxedUi", "args": {"html": "<p>Steps</p>", **code}}
        return diagrams.activity(call)["content"]["html"][0]

    tag = '<script src="/visualization-assets/dagre.min.js"></script>'
    assert html(jsFunctions="const g = new dagre.graphlib.Graph();") == tag + "<p>Steps</p>"
    loaded = f"<head>{tag}</head>"
    assert html(html=loaded, jsFunctions="dagre.layout(g)") == loaded
    assert html(jsFunctions="const chart = 1;") == "<p>Steps</p>"
