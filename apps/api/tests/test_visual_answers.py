"""A visual answer: the answer's first sentence, one checked surface, then the rest."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Self

import httpx
import openai
import pytest
from ag_ui.core import RunAgentInput
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from knowledge_assistant.chat import generation
from knowledge_assistant.tables.discovery import carried_tables
from knowledge_assistant.visualizations import surfaces, visual_agent
from knowledge_assistant.visualizations.surfaces import SurfaceRefused

CATALOG = json.loads(
    (Path(__file__).resolve().parents[2] / "web" / "tests" / "visual-catalog.json").read_text(
        "utf-8"
    )
)
UI = {
    "guide": "Generative UI guide: components.",
    "catalog": CATALOG,
    "catalog_id": CATALOG["catalogId"],
    "tool_parameters": {"type": "object"},
}
RESULT = {
    "key": "q1",
    "columns": [
        {"name": "site", "role": "label", "label": "Site", "places": None},
        {"name": "rate", "role": "value", "label": "Rate", "type": "percent", "places": 1},
    ],
    "rows": [["North", 10.12], ["South", 5.49]],
    "truncated": False,
    "source": 2,
}


def bars(min_value: float = 0) -> dict:
    """A render_ui call drawing the query as bars."""
    chart = {"id": "root", "component": "Chart", "chartType": "bar", "data": {"@path": "/q1"}}
    chart |= {"xKey": "site", "series": ["rate"], "yAxis": {"min": min_value}}
    create = {"surfaceId": "rates", "components": [chart]}
    return {"target": "chat", "operations": [{"version": "1.0", "createSurface": create}]}


class Drawer:
    """The visual agent's model, answering each call with the next render_ui arguments."""

    def __init__(self, calls: list[dict]) -> None:
        self.calls = iter(calls)
        self.prompts: list[list] = []

    def bind_tools(self, tools: list, **options: object) -> Self:
        assert [tool["name"] for tool in tools] == ["render_ui", "draw_flowchart"]
        assert options["tool_choice"] == "any"
        return self

    async def ainvoke(self, messages: list) -> AIMessage:
        self.prompts.append(list(messages))
        args = next(self.calls)
        name = "draw_flowchart" if isinstance(args, dict) and "nodes" in args else "render_ui"
        call = {"name": name, "id": f"c{len(self.prompts)}", "args": args}
        if isinstance(call["args"], str):
            return AIMessage(content="", invalid_tool_calls=[call | {"error": "not JSON"}])
        return AIMessage(content="", tool_calls=[call])


async def test_a_refused_surface_gets_one_correction_and_is_drawn_with_its_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawer = Drawer([bars(min_value=4), bars()])
    monkeypatch.setattr(visual_agent, "chat_model", lambda *_, **__: drawer)
    brief = {"point": "Rates by site", "queries": ["q1"], "sources": [3]}
    # Sources are numbered by their place, as the answer's state holds them.
    sources = [{"text": "Site list."}, {"text": "Rates sheet."}, {"text": "Rates count leave."}]
    drawn = await visual_agent.draw(brief, UI, {"q1": RESULT}, sources, "Rates?", "en", None)
    task = json.loads(drawer.prompts[0][1].content)
    assert task["passages"] == [{"n": 3, "text": "Rates count leave."}]
    refusal = drawer.prompts[1][-1]
    assert isinstance(refusal, ToolMessage) and "set yAxis.min to 0" in refusal.content
    assert UI["guide"] in drawer.prompts[0][0].content
    model = drawn.activity["content"]["operations"][0]["createSurface"]["dataModel"]
    assert model["q1"] == [
        {"site": "North", "rate": 10.1, "rate_shown": "10.1", "_name": "North"}
        | {"_labels": {"site": "Site", "rate": "Rate (%)"}},
        {"site": "South", "rate": 5.5, "rate_shown": "5.5", "_name": "South"},
    ]
    assert drawn.sources == [2, 3] and "bar chart of q1" in drawn.shown


async def test_an_edit_reads_the_visual_it_changes_without_its_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawer = Drawer([bars(), bars()])
    monkeypatch.setattr(visual_agent, "chat_model", lambda *_, **__: drawer)
    brief = {"point": "Rates", "queries": ["q1"], "sources": []}
    drawn = await visual_agent.draw(brief, UI, {"q1": RESULT}, [], "Rates?", "en", None)
    state = {"visualization_context": {"visualization": {"activities": [drawn.activity]}}}
    current = generation._current_surface(state)
    edit = brief | {"point": "untrusted-point"}
    await visual_agent.draw(edit, UI, {"q1": RESULT}, [], "untrusted-question", "en", current)
    system, human = drawer.prompts[1][:2]
    task = json.loads(human.content)
    assert "untrusted-" not in system.content
    assert (task["question"], task["point"]) == ("untrusted-question", "untrusted-point")
    [operation] = task["current_visual"]
    chart = bars()["operations"][0]["createSurface"]["components"]
    assert operation["createSurface"]["components"] == chart
    assert operation["createSurface"]["dataModel"] == {}
    # The reader's saved visual keeps the rows it draws.
    assert drawn.activity["content"]["operations"][0]["createSurface"]["dataModel"]["q1"]


async def test_a_query_of_more_rows_than_a_visual_holds_is_not_drawn_in_part() -> None:
    brief = {"point": "Rates", "queries": ["q1"], "sources": []}
    results = {"q1": RESULT | {"truncated": True}}
    with pytest.raises(SurfaceRefused, match="more rows than a visual can draw"):
        await visual_agent.draw(brief, UI, results, [], "Rates?", "en", None)


async def test_a_surface_whose_arguments_are_not_json_gets_a_correction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawer = Drawer(['{"target":"chat","operations":[}', bars()])
    monkeypatch.setattr(visual_agent, "chat_model", lambda *_, **__: drawer)
    brief = {"point": "Rates", "queries": ["q1"], "sources": []}
    drawn = await visual_agent.draw(brief, UI, {"q1": RESULT}, [], "Rates?", "en", None)
    refusal = drawer.prompts[1][-1]
    assert isinstance(refusal, ToolMessage) and "not valid JSON" in refusal.content
    assert refusal.tool_call_id == "c1" and "bar chart of q1" in drawn.shown


@pytest.mark.parametrize("stalls", [1, 2])
async def test_a_stalled_call_is_asked_again_once_before_the_answer_goes_on_in_prose(
    monkeypatch: pytest.MonkeyPatch, stalls: int
) -> None:
    class Stalling(Drawer):
        async def ainvoke(self, messages: list) -> AIMessage:
            if len(self.prompts) < stalls:
                self.prompts.append(list(messages))
                raise openai.APITimeoutError(request=httpx.Request("POST", "http://litellm"))
            return await super().ainvoke(messages)

    drawer = Stalling([bars()])
    monkeypatch.setattr(visual_agent, "chat_model", lambda *_, **__: drawer)
    brief = {"point": "Rates", "queries": ["q1"], "sources": []}
    drawing = visual_agent.draw(brief, UI, {"q1": RESULT}, [], "Rates?", "en", None)
    if stalls == 2:
        with pytest.raises(SurfaceRefused, match="too long"):
            await drawing
    else:
        assert "bar chart of q1" in (await drawing).shown


@pytest.mark.parametrize("sheet", ["Rates by site, 2018/19.", "Rates by site."])
async def test_a_number_the_querys_own_source_holds_may_be_written(
    monkeypatch: pytest.MonkeyPatch, sheet: str
) -> None:
    titled = bars()
    titled["operations"][0]["createSurface"]["components"][0]["title"] = "Rates, 2018/19"
    drawer = Drawer([titled, titled])
    monkeypatch.setattr(visual_agent, "chat_model", lambda *_, **__: drawer)
    brief = {"point": "Rates in 2018/19", "queries": ["q1"], "sources": []}
    # The query's source is the second one, the worksheet whose title names the year.
    sources = [{"text": "Site list."}, {"text": sheet}]
    drawing = visual_agent.draw(brief, UI, {"q1": RESULT}, sources, "Rates?", "en", None)
    if "2018/19" in sheet:
        assert "bar chart of q1" in (await drawing).shown
    else:
        with pytest.raises(SurfaceRefused, match="lack: 19, 2018"):
            await drawing


async def test_a_surface_refused_twice_is_not_drawn(monkeypatch: pytest.MonkeyPatch) -> None:
    drawer = Drawer([bars(min_value=4), bars(min_value=4)])
    monkeypatch.setattr(visual_agent, "chat_model", lambda *_, **__: drawer)
    brief = {"point": "Rates", "queries": ["q1"], "sources": []}
    with pytest.raises(SurfaceRefused, match="yAxis.min"):
        await visual_agent.draw(brief, UI, {"q1": RESULT}, [], "Rates?", "en", None)


class Writer:
    """The answer model: a sentence with a ShowVisual call, then the rest of the prose."""

    def __init__(self, replies: list[AIMessageChunk]) -> None:
        self.replies = iter(replies)
        self.bound: list[list] = []

    def bind_tools(self, tools: list, **_: object) -> Self:
        self.bound.append([getattr(tool, "__name__", tool) for tool in tools])
        return self

    def bind(self, **_: object) -> Self:
        self.bound.append([])
        return self

    async def astream(self, _: list) -> AsyncIterator[AIMessageChunk]:
        yield next(self.replies)


def answer_state(**extra: object) -> dict:
    analysis = SimpleNamespace(intent="knowledge", question="Rates by site", language="en")
    return {"question": "Show rates by site", "analysis": analysis, "sources": [], **extra}


@pytest.mark.parametrize("refused", [False, True])
async def test_the_visual_shows_between_the_answer_sentence_and_the_rest(
    monkeypatch: pytest.MonkeyPatch, refused: bool
) -> None:
    call = {"name": "ShowVisual", "id": "v", "args": {"point": "Rates", "queries": ["q1"]}}
    writer = Writer(
        [
            AIMessageChunk(content="North leads at 10.1% [2]. ", tool_calls=[call]),
            AIMessageChunk(content="Rates count authorised absence too."),
        ]
    )
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: writer)
    activity = surfaces.activity(bars()["operations"], CATALOG["catalogId"])

    async def draw(brief: dict, ui: dict, results: dict, *_: object) -> visual_agent.Drawn:
        assert ui is UI and brief["queries"] == ["q1"] and "q1" in results
        if refused:
            raise SurfaceRefused("A bar chart's length is its value.")
        return visual_agent.Drawn(activity, "a bar chart of q1", [2])

    monkeypatch.setattr(visual_agent, "draw", draw)
    events: list[dict] = []
    state = answer_state(ui=UI, query_results={"q1": RESULT}, draws=True)
    state["sources"] = [{"document_id": "d1", "text": "Absence by site."}]
    result = await generation.respond(state, "Answer.", "medium", events.append)
    kinds = [e["event"] for e in events if e["event"] != "status"]
    assert writer.bound == [["SearchDocuments", "ShowVisual"], []]
    if refused:
        assert kinds == ["token", "token"] and result["visualization"] is None
        return
    assert kinds == ["token", "activity", "token"]
    assert result["visualization"]["activities"] == [activity]
    assert result["visualization"]["sources"] == [2]
    assert result["answer"] == "North leads at 10.1% [2]. Rates count authorised absence too."
    # A turn's first word never touches the last turn's marker.
    loose = AIMessageChunk(content="Check it [1].")
    turn = generation._stream_turn(Writer([loose]), [], lambda _: None, "A [2].")
    assert (await turn)[1] == " Check it [1]."


@pytest.mark.parametrize(
    "intent,ui", [("catalog", UI), ("knowledge", None)], ids=["catalog", "no-renderer"]
)
async def test_a_catalog_answer_or_a_client_without_visuals_binds_no_visual_tool(
    monkeypatch: pytest.MonkeyPatch, intent: str, ui: dict | None
) -> None:
    class Model:
        def bind_tools(self, *args: object, **kwargs: object) -> Self:
            raise AssertionError("No tools expected")

        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            yield AIMessageChunk(content="No visual.")

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model())
    state = answer_state(ui=ui, visualization_requested=True)
    state["analysis"].intent = intent
    result = await generation.respond(state, "Answer.", "medium", lambda _: None)
    assert result["visualization"] is None and result["status"] == "completed"


async def test_the_model_cannot_call_a_tool_it_was_not_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Model:
        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            call = {"name": "ShowVisual", "id": "call", "args": {"point": "x"}}
            yield AIMessageChunk(content="", tool_calls=[call])

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model())
    events: list[dict] = []
    with pytest.raises(ValueError, match="unavailable tool"):
        await generation.respond(answer_state(), "Answer.", "medium", events.append)
    assert all(item["event"] == "status" for item in events)


def run(tools: list[dict], context: list[dict], props: dict) -> RunAgentInput:
    return RunAgentInput.model_validate(
        {
            "threadId": "t",
            "runId": "r",
            "state": {},
            "messages": [{"id": "u", "role": "user", "content": "Rates?"}],
            "tools": tools,
            "context": context,
            "forwardedProps": props,
        }
    )


RENDER = {"name": "render_ui", "description": "Render.", "parameters": {"type": "object"}}
GUIDE = {"description": "Generative UI guide: available components.", "value": "Use Chart."}
OFFER = {"copilotkit": {"ui": {"1.0": {"inlineCatalogs": [CATALOG]}}}}


def test_a_client_offers_its_guide_catalog_and_render_tool_or_nothing() -> None:
    offered = visual_agent.offered_ui(run([RENDER], [GUIDE], OFFER))
    assert offered == {
        "guide": "Use Chart.",
        "catalog": CATALOG,
        "catalog_id": CATALOG["catalogId"],
        "tool_parameters": {"type": "object"},
    }
    assert visual_agent.offered_ui(run([], [], {})) is None


@pytest.mark.parametrize(
    "tools,context,props",
    [
        ([{**RENDER, "name": "generateSandboxedUi"}], [GUIDE], OFFER),
        ([RENDER, RENDER], [GUIDE], OFFER),
        ([RENDER], [], OFFER),
        ([RENDER], [GUIDE], {}),
        ([RENDER], [{**GUIDE, "value": "x" * 80_001}], OFFER),
    ],
    ids=["other-tool", "two-tools", "no-guide", "no-catalog", "long-guide"],
)
def test_a_malformed_offer_is_refused(tools: list, context: list, props: dict) -> None:
    with pytest.raises(ValueError):
        visual_agent.offered_ui(run(tools, context, props))


async def test_a_call_with_invalid_arguments_can_be_corrected_before_the_visual(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    long = {"name": "ShowVisual", "id": "a", "args": {"point": "x" * 601}}
    short = {"name": "ShowVisual", "id": "b", "args": {"point": "Steps", "sources": [1]}}
    writer = Writer(
        [
            AIMessageChunk(content="Report it online. ", tool_calls=[long]),
            AIMessageChunk(content="", tool_calls=[short]),
            AIMessageChunk(content="Keep a record."),
        ]
    )
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: writer)
    activity = surfaces.activity(bars()["operations"], CATALOG["catalogId"])

    async def draw(*_: object) -> visual_agent.Drawn:
        return visual_agent.Drawn(activity, "a list of steps", [1])

    monkeypatch.setattr(visual_agent, "draw", draw)
    state = answer_state(
        ui=UI, draws=True, sources=[{"document_id": "d1", "text": "Report online."}]
    )
    result = await generation.respond(state, "Answer.", "medium", lambda _: None)
    assert writer.bound == [
        ["SearchDocuments", "ShowVisual"],
        ["SearchDocuments", "ShowVisual"],
        [],
    ]
    assert result["visualization"]["activities"] == [activity]


@pytest.mark.parametrize(
    ("requested", "draws", "reminded"),
    [(True, True, True), (False, True, True), (False, False, False)],
    ids=["asked", "expected", "neither"],
)
async def test_a_visual_asked_for_or_expected_that_the_answer_forgot_is_offered_once(
    monkeypatch: pytest.MonkeyPatch, requested: bool, draws: bool, reminded: bool
) -> None:
    call = {"name": "ShowVisual", "id": "v", "args": {"point": "Steps", "sources": [1]}}
    writer = Writer(
        [
            AIMessageChunk(content="Check it, report it and keep a record."),
            AIMessageChunk(content="", tool_calls=[call]),
            AIMessageChunk(content=" Records are kept for three years."),
        ]
    )
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: writer)
    activity = surfaces.activity(bars()["operations"], CATALOG["catalogId"])

    async def draw(*_: object) -> visual_agent.Drawn:
        return visual_agent.Drawn(activity, "a list of steps", [1])

    monkeypatch.setattr(visual_agent, "draw", draw)
    state = answer_state(
        ui=UI,
        draws=draws,
        sources=[{"document_id": "d1", "text": "Report."}],
        visualization_requested=requested,
    )
    result = await generation.respond(state, "Answer.", "medium", lambda _: None)
    assert (result["visualization"] is not None) is reminded


async def test_a_visual_records_the_tables_it_read_for_a_follow_up_to_query_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call = {"name": "ShowVisual", "id": "v", "args": {"point": "Rates", "queries": ["q1"]}}
    writer = Writer(
        [
            AIMessageChunk(content="Rates differ. ", tool_calls=[call]),
            AIMessageChunk(content="Done."),
        ]
    )
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: writer)
    activity = surfaces.activity(bars()["operations"], CATALOG["catalogId"])

    async def draw(*_: object) -> visual_agent.Drawn:
        return visual_agent.Drawn(activity, "a bar chart of q1", [2])

    monkeypatch.setattr(visual_agent, "draw", draw)
    document = {"_id": "d1", "filename": "Absence.xlsx"}
    state = answer_state(
        ui=UI,
        draws=True,
        sources=[{"document_id": "d1", "text": "Rates."}],
        table_candidates={"a1": (document, {"table": "Table 1.1"})},
        query_results={"q1": {**RESULT, "tables": ["a1"]}},
    )
    result = await generation.respond(state, "Answer.", "medium", lambda _: None)
    tables = [{"alias": "a1", "document_id": "d1", "table": "Table 1.1"}]
    assert result["visualization"]["tables"] == tables
    follow_up = {"visualization_context": {"visualization": result["visualization"]}}
    assert carried_tables(follow_up) == tables


async def test_a_visual_called_before_the_answer_waits_for_its_sentence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call = {"name": "ShowVisual", "id": "v", "args": {"point": "Rates", "queries": ["q1"]}}
    again = {**call, "id": "w"}
    writer = Writer(
        [
            AIMessageChunk(content="", tool_calls=[call]),
            AIMessageChunk(content="North leads at 10.1% [2]. ", tool_calls=[again]),
            AIMessageChunk(content="Rates are shares of sessions."),
        ]
    )
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: writer)
    activity = surfaces.activity(bars()["operations"], CATALOG["catalogId"])

    async def draw(*_: object) -> visual_agent.Drawn:
        return visual_agent.Drawn(activity, "a bar chart of q1", [2])

    monkeypatch.setattr(visual_agent, "draw", draw)
    events: list[dict] = []
    state = answer_state(
        ui=UI,
        draws=True,
        sources=[{"document_id": "d1", "text": "Rates."}],
        query_results={"q1": RESULT},
    )
    result = await generation.respond(state, "Answer.", "medium", events.append)
    order = [e["event"] for e in events if e["event"] in ("token", "activity")]
    assert order == ["token", "activity", "token"]
    assert result["visualization"] is not None


async def test_the_visual_stays_possible_once_the_table_calls_are_spent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = [{"name": "RunSql", "id": f"s{n}", "args": {"sql": "SELECT 1"}} for n in range(9)]
    call = {"name": "ShowVisual", "id": "v", "args": {"point": "Rates", "queries": ["q1"]}}
    writer = Writer(
        [
            AIMessageChunk(content="", tool_calls=queries),
            AIMessageChunk(content="Rates differ. ", tool_calls=[call, {**call, "id": "w"}]),
            AIMessageChunk(content="Done."),
        ]
    )
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: writer)
    replies: list[str] = []
    answered = generation.Loop.call

    async def call_once(loop: generation.Loop, tool: dict) -> str:
        if tool["name"] == "ShowVisual":
            return await answered(loop, tool)
        replies.append("ran")
        return "ran"

    monkeypatch.setattr(generation.Loop, "call", call_once)
    activity = surfaces.activity(bars()["operations"], CATALOG["catalogId"])
    drawn: list[dict] = []

    async def draw(brief: dict, *_: object) -> visual_agent.Drawn:
        drawn.append(brief)
        return visual_agent.Drawn(activity, "a bar chart of q1", [2])

    monkeypatch.setattr(visual_agent, "draw", draw)
    document = {"_id": "d1", "filename": "Absence.xlsx"}
    state = answer_state(
        ui=UI,
        draws=True,
        table_candidates={"a1": (document, {"table": "Table 1.1"})},
        query_results={"q1": RESULT},
    )
    result = await generation.respond(state, "Answer.", "medium", lambda _: None)
    # Eight queries run, the ninth is refused and the visual still has its own call.
    assert len(replies) == generation.MAX_QUERIES
    assert writer.bound == [["DescribeTable", "RunSql", "ShowVisual"], ["ShowVisual"], []]
    assert len(drawn) == 1 and result["visualization"]["activities"] == [activity]


FLOW = {
    "title": "When to report",
    "nodes": [
        {"id": "start", "kind": "start", "label": "An accident at work"},
        {"id": "ask", "kind": "decision", "label": "Was someone injured?"},
        {"id": "yes", "kind": "outcome", "label": "Report it"},
        {"id": "no", "kind": "outcome", "label": "Record it"},
    ],
    "edges": [
        {"origin": "start", "target": "ask"},
        {"origin": "ask", "target": "yes", "label": "Yes"},
        {"origin": "ask", "target": "no", "label": "No"},
    ],
}


async def test_a_decision_is_sent_as_its_graph_after_one_correction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unlabelled = {**FLOW, "edges": [{**edge, "label": ""} for edge in FLOW["edges"]]}
    drawer = Drawer([unlabelled, FLOW])
    monkeypatch.setattr(visual_agent, "chat_model", lambda *_, **__: drawer)
    brief = {"point": "When to report", "queries": [], "sources": [1]}
    sources = [{"document_id": "d1", "text": "Report an injury, and record every accident."}]
    drawn = await visual_agent.draw(brief, UI, {}, sources, "When?", "en", None)
    refusal = drawer.prompts[1][-1]
    assert isinstance(refusal, ToolMessage) and "labelled apart" in refusal.content
    nodes = surfaces.components(drawn.activity["content"]["operations"])
    drawing = next(node for node in nodes if node["component"] == "Flowchart")
    assert [edge["label"] for edge in drawing["edges"]] == ["", "Yes", "No"]
    assert {node["label"] for node in drawing["nodes"]} >= {"Report it", "Record it"}
