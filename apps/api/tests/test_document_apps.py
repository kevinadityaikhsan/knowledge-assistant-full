"""Native frontend tool streaming and bounded UI snapshots."""

import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Self
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessageChunk

from knowledge_assistant.chat import generation
from knowledge_assistant.visualizations import apps
from knowledge_assistant.visualizations.capabilities import SANDBOX
from knowledge_assistant.visualizations.models import UI_TOOL, ControlState, UiCode


@pytest.mark.parametrize("override", [None, "low"])
async def test_frontend_tool_streams_with_prose_and_uses_document_excerpts(
    monkeypatch: pytest.MonkeyPatch,
    override: str | None,
) -> None:
    code = {
        "initialHeight": 320,
        "css": "body{color:red}",
        "html": "<head></head><body><p>Revenue 12 [1]</p></body>",
        "jsFunctions": "",
        "jsExpressions": ["document.body.dataset.ready='yes'"],
    }
    raw = json.dumps(code)
    calls = []

    class Model:
        def bind_tools(self, tools: list, **options: object) -> Self:
            calls.append((tools, options))
            return self

        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            calls.append(prompt)
            yield AIMessageChunk(content="Revenue is 12 USD [1].")
            for index, fragment in enumerate([raw[:30], raw[30:90], raw[90:]]):
                yield AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "generateSandboxedUi" if index == 0 else None,
                            "id": "call-ui" if index == 0 else None,
                            "index": 0,
                            "args": fragment,
                        }
                    ],
                )

    model = Mock()

    def create_model(*args: object, **kwargs: object) -> Model:
        model(**kwargs)
        return Model()

    monkeypatch.setattr(generation, "chat_model", create_model)
    monkeypatch.setattr(generation, "guidance", AsyncMock(return_value="Design guidance"))
    state = {
        "question": "Visualize revenue",
        "analysis": SimpleNamespace(
            question="Visualize revenue", visualization_action="create", visualization_effort="high"
        ),
        "effort_override": override,
        "sources": [{"text": "Revenue is 12 USD."}],
        "ui_available": True,
    }
    events = []
    result = await generation.respond(
        state,
        "Answer from the supplied evidence.",
        "medium",
        events.append,
        {"numbered_sources": "Numbered source [1]: Revenue is 12 USD."},
    )
    assert calls[0][0] == [UI_TOOL] and calls[0][1]["parallel_tool_calls"] is False
    assert "tool_choice" not in calls[0][1]
    system, task = calls[1]
    assert system[0] == "system" and task[0] == "human"
    assert "Revenue is 12 USD" not in system[1]
    assert json.loads(task[1])["numbered_sources"] == "Numbered source [1]: Revenue is 12 USD."
    assert system[1].count("## Presentation task") == 1
    assert "## Runtime and output" in system[1]
    assert model.call_args.kwargs["reasoning_effort"] == (override or "high")
    assert result["reasoning_effort"] == (override or "high")
    assert [item["event"] for item in events] == ["status", "token", *["protocol"] * 5]
    assert events[0]["data"] == {"step": "writing", "effort": override or "high"}
    assert events[2]["data"]["type"] == "TOOL_CALL_START"
    assert events[-1]["data"] == {"type": "TOOL_CALL_END", "toolCallId": "call-ui"}
    assert (
        "".join(
            item["data"]["delta"] for item in events if item["data"].get("type") == "TOOL_CALL_ARGS"
        )
        == raw
    )
    assert result["visualization"]["activities"][0]["id"] == "call-ui-activity"
    assert result["tool_call_ids"] == ["call-ui"] and result["answer"].startswith("Revenue")


async def test_unavailable_design_guidance_keeps_the_grounded_prose_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Model:
        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            assert "Answer from the sources in prose" in prompt[0][1]
            yield AIMessageChunk(content="Revenue is 12 USD [1].")

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model())

    def unavailable(*args: object, **kwargs: object) -> None:
        raise RuntimeError("Unavailable")

    monkeypatch.setattr(apps, "_guidance", None)
    monkeypatch.setattr(apps, "streamable_http_client", unavailable)
    state = {
        "question": "Visualize revenue",
        "analysis": SimpleNamespace(question="Revenue", visualization_action="create"),
        "sources": [{"text": "Revenue is 12 USD."}],
        "ui_available": True,
    }
    result = await generation.respond(
        state, "Source [1]: Revenue is 12 USD.", "medium", lambda _: None
    )
    assert result["status"] == "completed" and result["visualization"] is None
    assert result["answer"] == "Revenue is 12 USD [1]."
    assert result["reasoning_effort"] == "medium"


@pytest.mark.parametrize(
    "visual_intent,sources", [("none", [{"text": "Revenue: 12"}]), ("create", [])]
)
async def test_text_intent_and_missing_evidence_never_bind_ui_tools(
    monkeypatch: pytest.MonkeyPatch, visual_intent: str, sources: list[dict]
) -> None:
    guidance = AsyncMock()
    monkeypatch.setattr(generation, "guidance", guidance)

    class Model:
        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            assert "Assess the current source excerpts first" in prompt[0][1]
            yield AIMessageChunk(content="The documents do not support the requested comparison.")

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model())
    state = {
        "question": "Compare revenue",
        "analysis": SimpleNamespace(question="Revenue", visualization_action=visual_intent),
        "sources": sources,
        "ui_available": True,
        "visualization_requested": True,
    }
    result = await generation.respond(state, "Current excerpts", "medium", lambda _: None)
    assert result["visualization"] is None and result["status"] == "completed"
    guidance.assert_not_awaited()


async def test_model_cannot_stream_an_unbound_visual_tool() -> None:
    class Model:
        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {"name": "generateSandboxedUi", "id": "call", "index": 0, "args": "{}"}
                ],
            )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(generation, "chat_model", lambda *_, **__: Model())
        events = []
        with pytest.raises(ValueError, match="unavailable frontend tool"):
            await generation.respond(
                {
                    "analysis": SimpleNamespace(question="Unknown", visualization_action="create"),
                    "question": "Unknown",
                    "sources": [],
                    "visualization_requested": True,
                },
                "No evidence",
                "medium",
                events.append,
            )
    assert all(item["event"] == "status" for item in events)


@pytest.mark.parametrize("name", ["delete_document", "fetch"])
def test_model_cannot_introduce_server_tools(name: str) -> None:
    with pytest.raises(ValueError, match="unsupported"):
        generation.ToolStream(lambda _: None, [SANDBOX]).append(
            {"name": name, "id": "call", "args": "{}"}
        )


def test_stream_code_limit_is_enforced_before_forwarding_excess_bytes() -> None:
    events = []
    stream = generation.ToolStream(events.append, [SANDBOX])
    with pytest.raises(ValueError, match="size limit"):
        stream.append({"name": "generateSandboxedUi", "id": "call", "args": "x" * 128001})
    assert len(events) == 1 and events[0]["data"]["type"] == "TOOL_CALL_START"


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

    monkeypatch.setattr(apps, "_guidance", None)
    monkeypatch.setattr(apps, "_failed_at", -apps.RETRY_SECONDS)
    monkeypatch.setattr(apps, "streamable_http_client", unavailable)
    assert await apps.guidance() == "" and await apps.guidance() == ""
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
