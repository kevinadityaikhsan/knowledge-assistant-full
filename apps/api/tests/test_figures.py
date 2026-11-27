"""Server-bound bar figures: binding, refusals, delivery order and storage."""

import json
import os
from collections.abc import AsyncIterator
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Self
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from langchain_core.messages import AIMessageChunk

from knowledge_assistant.chat import generation, stream
from knowledge_assistant.visualizations import figures, matrix
from knowledge_assistant.visualizations.capabilities import BAR, MATRIX, SANDBOX, Capability
from knowledge_assistant.visualizations.capabilities import TABLE as LISTING
from knowledge_assistant.visualizations.figures import FigureRefused, bar
from knowledge_assistant.visualizations.models import VisualizationOut

FIXTURE = Path(__file__).resolve().parents[2] / "web" / "tests" / "figure-bar.json"
RESULT = {
    "filename": "Pupil absence tables - England 2018-2019.xlsx",
    "worksheet": "Table 1.1",
    "columns": [
        {"name": "row_group", "kind": "label", "header": "School type", "letter": None},
        {"name": "rate", "kind": "value", "header": "Overall absence, 2018/19", "letter": "I"},
        {"name": "rate_shown", "kind": "shown", "header": "", "letter": "I"},
        {"name": "_row", "kind": "row", "header": "", "letter": None},
        {"name": "note", "kind": "other", "header": "Note", "letter": None},
    ],
    "rows": [
        ["State-funded primary schools", 4.02882, "4.0", 28, "a"],
        ["State-funded secondary schools", 5.4899, "5.5", 39, "b"],
        ["Special schools", 10.1274, "10.1", 50, "c"],
    ],
    "truncated": False,
}
PROSE = {
    "document_id": "d1",
    "filename": "Guide.pdf",
    "chunk_id": "c1",
    "page_start": 1,
    "page_end": 1,
    "text": "x",
}
TABLE = {
    "document_id": "d2",
    "filename": RESULT["filename"],
    "chunk_id": None,
    "page_start": 1,
    "page_end": 1,
    "worksheet": "Table 1.1",
    "cell_range": "B10:I52",
    "text": "Verified SQL over the native workbook",
    "result_key": "q1",
}
CALL = {"source": 2, "category": "row_group", "values": ["rate"]}


def figure(arguments: dict | None = None, result: dict | None = None) -> dict:
    return bar(arguments or CALL, [PROSE, TABLE], {"q1": result or RESULT})


def test_values_labels_and_cells_come_from_the_same_result_rows() -> None:
    content = figure()
    assert [item["label"] for item in content["categories"]] == [
        "State-funded primary schools",
        "State-funded secondary schools",
        "Special schools",
    ]
    [series] = content["series"]
    assert series["shown"] == ["4.0", "5.5", "10.1"]
    assert series["values"] == [4.02882, 5.4899, 10.1274]
    assert series["cells"] == ["I28", "I39", "I50"]
    assert content["title"] == "Overall absence, 2018/19 by School type"
    assert content["source"] == {"n": 2, "document": RESULT["filename"], "worksheet": "Table 1.1"}
    assert content["order"] is None and content["caveats"] == []


def test_the_shared_browser_fixture_is_the_materializer_output() -> None:
    content = figure()
    if os.environ.get("UPDATE_FIXTURES"):
        FIXTURE.write_text(json.dumps(content, indent=2) + "\n", "utf-8", newline="\n")
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == content


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ({**CALL, "source": 1}, "not a query result"),
        ({**CALL, "source": 9}, "not a query result"),
        ({**CALL, "category": "rate"}, "label column"),
        ({**CALL, "values": ["note"]}, "stored value column"),
        ({**CALL, "values": ["rate", "rate"]}, "appears once"),
        ({**CALL, "order": "note"}, "sort"),
        ({**CALL, "extra": 1}, "incomplete"),
    ],
)
def test_calls_the_evidence_cannot_support_are_refused(arguments: dict, reason: str) -> None:
    with pytest.raises(FigureRefused, match=reason):
        figure(arguments)


def drop_row_numbers(result: dict) -> None:
    del result["columns"][3]
    for row in result["rows"]:
        del row[3]


@pytest.mark.parametrize(
    "change",
    [
        drop_row_numbers,
        lambda result: result["rows"][0].__setitem__(2, None),
        lambda result: result["rows"][0].__setitem__(1, "4.0"),
        lambda result: result["rows"][0].__setitem__(3, "28"),
        lambda result: result["rows"][0].__setitem__(3, True),
        lambda result: result["rows"][0].__setitem__(3, 0),
        lambda result: result["rows"][0].__setitem__(3, 39),
        lambda result: result["rows"][0].__setitem__(1, float("nan")),
        lambda result: result["rows"][0].__setitem__(1, float("inf")),
        lambda result: result["rows"].clear(),
    ],
)
def test_results_without_rows_displayed_text_or_numbers_are_refused(change: object) -> None:
    result = deepcopy(RESULT)
    change(result)
    with pytest.raises(FigureRefused):
        figure(result=result)


def test_totals_and_hidden_rows_stay_out_with_a_caveat() -> None:
    single = {**deepcopy(RESULT), "row_meta": {"39": {"kind": "total"}, "50": {"hidden": True}}}
    single["rows"][1][0] = None
    with pytest.raises(FigureRefused, match="at least two bars"):
        figure(result=single)
    result = deepcopy(single)
    result["rows"].append(["All schools", 4.7, "4.7", 17, "d"])
    content = figure(result=result)
    assert [item["row"] for item in content["categories"]] == [28, 17]
    assert content["caveats"] == ["Leaves out total rows and rows the workbook hides."]


def test_a_displayed_text_column_named_as_a_value_draws_the_value_it_shows() -> None:
    content = figure({**CALL, "values": ["rate_shown"], "order": "rate_shown"})
    assert content == figure({**CALL, "order": "rate"})


def test_a_hidden_label_column_draws_only_when_asked_and_caveats_name_kept_rows() -> None:
    result = deepcopy(RESULT)
    result["columns"][0]["hidden"] = True
    with pytest.raises(FigureRefused, match="hides"):
        figure(result=result)
    content = figure({**CALL, "include": ["hidden"]}, result)
    assert content["caveats"][-1] == "Includes rows or columns the workbook hides."
    # A hidden total stays out when only totals are asked for, so no total is said to be in.
    hidden_total = {**deepcopy(RESULT), "row_meta": {"39": {"kind": "total", "hidden": True}}}
    assert figure({**CALL, "include": ["totals"]}, hidden_total)["caveats"] == [
        "Leaves out rows the workbook hides."
    ]


def test_missing_values_keep_their_bar_without_a_cell() -> None:
    result = deepcopy(RESULT)
    result["rows"][1][1:3] = [None, None]
    [series] = figure(result=result)["series"]
    assert series["values"][1] is None and series["cells"] == ["I28", None, "I50"]


def test_truncated_results_and_oversized_figures() -> None:
    assert figure(result={**RESULT, "truncated": True, "limit": 3})["caveats"] == [
        "Shows 3 rows of a longer result.",
        "The query keeps 3 rows.",
    ]
    many = {**deepcopy(RESULT), "rows": [[f"Group {n}", n, str(n), n, ""] for n in range(1, 102)]}
    with pytest.raises(FigureRefused, match="at most 100"):
        figure(result=many)


def test_a_figure_call_sends_a_placeholder_and_keeps_its_arguments_on_the_server() -> None:
    events: list[dict] = []
    tools = generation.ToolStream(events.append, [BAR, SANDBOX])
    tools.append({"name": "showBarFigure", "id": "fig", "index": 0, "args": '{"source": 2'})
    tools.append({"index": 0, "args": ', "category": "row_group"}'})
    tools.append({"name": "generateSandboxedUi", "id": "ui", "index": 1, "args": "{}"})
    assert [event["data"]["type"] for event in events] == ["ACTIVITY_SNAPSHOT"]
    assert events[0]["data"]["messageId"] == "fig-activity"
    assert events[0]["data"]["content"] == figures.pending()
    assert tools.calls[1]["dropped"] is True


@pytest.mark.parametrize(
    ("capability", "chars", "too_long"),
    [(BAR, figures.MAX_CALL_CHARS, True), (MATRIX, figures.MAX_CALL_CHARS, False)],
)
def test_a_figure_call_past_its_own_limit_is_refused_and_the_answer_goes_on(
    capability: Capability, chars: int, too_long: bool
) -> None:
    events: list[dict] = []
    tools = generation.ToolStream(events.append, [capability])
    name = capability.tool["name"]
    tools.append({"name": name, "id": "fig", "index": 0, "args": "x" * (chars + 1)})
    assert tools.calls[0]["too_long"] is too_long
    if too_long:
        call = {"name": name, "id": "fig", "args": {}}
        [activity], _ = generation._activities(tools, [call], {})
        assert activity["content"] == figures.refused(generation.TOO_LONG, capability.kind)


def test_a_visual_call_after_the_first_never_reaches_the_browser() -> None:
    events: list[dict] = []
    tools = generation.ToolStream(events.append, [BAR, SANDBOX])
    tools.append({"name": "generateSandboxedUi", "id": "ui", "index": 0, "args": "{}"})
    tools.append({"name": "showBarFigure", "id": "fig", "index": 1, "args": "{}"})
    assert [event["data"]["type"] for event in events] == ["TOOL_CALL_START", "TOOL_CALL_ARGS"]


class Model:
    """A chat model that records its tools and streams prose, then one figure call."""

    def __init__(self, calls: list) -> None:
        self.calls = calls

    def bind_tools(self, tools: list, **options: object) -> Self:
        self.calls.append(tools)
        return self

    async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
        self.calls.append(prompt)
        yield AIMessageChunk(content="Special schools have the highest rate [2].")
        part = {"name": "showBarFigure", "id": "fig", "index": 0, "args": json.dumps(CALL)}
        yield AIMessageChunk(content="", tool_call_chunks=[part])


def answer_state(renderers: list[str]) -> dict:
    return {
        "question": "Compare absence by school type",
        "analysis": SimpleNamespace(
            question="Compare absence", visualization_action="create", visualization_effort="high"
        ),
        "sources": [PROSE, TABLE],
        "query_results": {"q1": RESULT},
        "renderers": renderers,
    }


async def test_a_run_offers_the_figure_only_to_a_client_that_draws_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model(calls))
    events: list[dict] = []
    result = await generation.respond(
        answer_state(["knowledge-figure"]), "Answer.", "low", events.append
    )
    assert calls[0] == [BAR.tool, LISTING.tool] and "showBarFigure draws" in calls[1][0][1]
    assert result["tool_call_ids"] == [] and result["reasoning_effort"] == "low"
    [activity] = result["visualization"]["activities"]
    assert activity["id"] == "fig-activity" and activity["content"]["status"] == "ready"
    assert activity["content"]["series"][0]["cells"] == ["I28", "I39", "I50"]
    assert result["visualization"]["title"] == "Overall absence, 2018/19 by School type"
    assert [event["data"].get("type") for event in events if event["event"] == "protocol"] == [
        "ACTIVITY_SNAPSHOT"
    ]

    class Prose:
        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            yield AIMessageChunk(content="Prose only.")

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Prose())
    plain = await generation.respond(answer_state([]), "Answer.", "low", lambda _: None)
    assert plain["visualization"] is None


async def test_the_figure_keeps_its_place_and_arrives_after_the_save(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room = {"_id": ObjectId(), "title_source": "user", "space_ids": ["finance"]}
    saved: list[dict] = []
    monkeypatch.setattr(
        stream,
        "messages",
        SimpleNamespace(insert_one=AsyncMock(side_effect=lambda item: saved.append(item))),
    )
    monkeypatch.setattr(
        stream,
        "chatrooms",
        SimpleNamespace(find_one=AsyncMock(return_value=room), update_one=AsyncMock()),
    )
    active = AsyncMock(side_effect=lambda message, _: message["visualization_sources"])
    monkeypatch.setattr(stream.visuals, "active_sources", active)
    run = stream.AnswerRun(room, {"_id": ObjectId()}, "Compare absence", None)
    run.status = "completed"
    run.token("Special schools are highest.")
    placeholder = {"type": "ACTIVITY_SNAPSHOT", "messageId": "fig-activity"}
    run.body_parts.append({"type": "activity", "id": "fig-activity"})
    run.placeholders.append(placeholder["messageId"])
    run.token(" See [2].")
    content = figure()
    run.sources = [PROSE, TABLE]
    run.visualization = {
        "title": "Absence",
        "activities": [
            {
                "id": "fig-activity",
                "role": "activity",
                "activityType": figures.FIGURE_TYPE,
                "content": content,
            }
        ],
        "view": {"state": {}},
    }
    await run.check_visual()
    assert [source["n"] for source in run.visual["visualization_sources"]] == [2]
    assert run.figure_events()[0]["data"]["content"] == content
    await run.save(None)
    [message] = saved
    assert [part["type"] for part in message["parts"]] == ["text", "activity", "text"]
    assert [citation["n"] for citation in message["citations"]] == [2]
    assert "query_results" not in json.dumps(message, default=str)
    assert PROSE["filename"] not in json.dumps(message, default=str)
    # The next edit of this view answers from what was saved, without the unused source.
    from knowledge_assistant.visualizations import service

    message = {**message, "_id": ObjectId(), "visualization_root_id": "root"}
    monkeypatch.setattr(service, "owned_message", AsyncMock(return_value=(message, room)))
    monkeypatch.setattr(service, "active_sources", active)
    context = await service.context(room, {"_id": ObjectId()}, str(message["_id"]))
    state = {
        **answer_state(["knowledge-figure"]),
        "sources": context["sources"],
        "visualization_context": context,
    }
    edit = generation._answer_context(state, None, True)
    assert PROSE["filename"] not in json.dumps([context, edit], default=str)
    assert "4.02882" in edit["selected_visual"]["source"]
    assert "4.02882" in json.dumps(message["visualization"])


async def test_withdrawing_a_source_the_figure_does_not_use_keeps_the_figure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room = {"_id": ObjectId(), "title_source": "user", "space_ids": ["finance"]}
    monkeypatch.setattr(stream, "chatrooms", SimpleNamespace(find_one=AsyncMock(return_value=room)))

    async def active(message: dict, _: dict) -> list[dict]:
        return [
            s for s in message["visualization_sources"] if s["document_id"] != PROSE["document_id"]
        ]

    monkeypatch.setattr(stream.visuals, "active_sources", active)
    for prose, kept in [("Special schools are highest [2].", True), ("See [1].", False)]:
        run = stream.AnswerRun(room, {"_id": ObjectId()}, "Compare absence", None)
        run.status = "completed"
        run.token(prose)
        run.sources = [PROSE, TABLE]
        content = figure()
        activity = {"id": "fig-activity", "activityType": figures.FIGURE_TYPE, "content": content}
        run.visualization = {"title": "Absence", "activities": [activity], "view": {"state": {}}}
        await run.check_visual()
        assert (run.visualization is not None) is kept


async def test_a_refused_figure_keeps_the_prose_and_ends_its_placeholder() -> None:
    room = {"_id": ObjectId(), "title_source": "user", "space_ids": ["finance"]}
    run = stream.AnswerRun(room, {"_id": ObjectId()}, "Compare absence", None)
    run.status = "completed"
    run.token("Special schools are highest [2].")
    run.placeholders.append("fig-activity")
    run.visualization = {
        "activities": [
            {
                "id": "fig-activity",
                "role": "activity",
                "activityType": figures.FIGURE_TYPE,
                "content": figures.refused("Source 2 is not a query result."),
            }
        ]
    }
    await run.check_visual()
    assert run.visualization is None
    assert run.visual == {"visualization_error": "Source 2 is not a query result."}
    [event] = run.figure_events()
    assert event["data"]["content"]["status"] == "refused"


def test_the_saved_view_response_types_figure_activities() -> None:
    view = {
        "id": "m",
        "title": "Absence",
        "activities": [
            {
                "id": "fig-activity",
                "role": "activity",
                "activityType": figures.FIGURE_TYPE,
                "content": figure(),
            }
        ],
        "read_only": False,
        "view": {"state": {}},
        "revision": 1,
        "updated_at": "2026-11-25T00:00:00Z",
        "citations": [],
        "visualization_sources": [TABLE],
    }
    shown = VisualizationOut.model_validate(view).model_dump()
    assert "visualization_sources" not in shown
    assert shown["activities"][0]["content"]["series"][0]["cells"] == ["I28", "I39", "I50"]
    with pytest.raises(ValueError):
        VisualizationOut.model_validate(
            {**view, "activities": [{**view["activities"][0], "activityType": "custom"}]}
        )


async def test_a_failed_save_refuses_the_figure_it_had_promised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room = {"_id": ObjectId(), "title_source": "user", "space_ids": ["finance"]}
    run = stream.AnswerRun(room, {"_id": ObjectId()}, "Compare absence", None)
    run.status = "completed"
    run.placeholders.append("fig-activity")
    content = figure()
    activity = {"id": "fig-activity", "activityType": figures.FIGURE_TYPE, "content": content}
    run.visual = {"visualization": {"activities": [activity]}}
    monkeypatch.setattr(stream, "_close", AsyncMock(side_effect=ConnectionError("MongoDB down")))
    assert await stream._saved(run, None, None, AsyncMock(), room["_id"], "owner") == ""
    [event] = run.figure_events()
    assert run.status == "failed"
    assert event["data"]["content"] == figures.refused("The answer could not be saved.")


def test_a_presentation_change_reorders_or_selects_the_saved_categories_only() -> None:
    saved = figure()
    content = figures.adjust(
        {"order": "Overall absence, 2018/19", "categories": ["special schools"]}, saved
    )
    assert content["order"] == 0 and content["selected"] == [50]
    assert content["series"] == saved["series"] and content["categories"] == saved["categories"]
    assert figures.adjust({"categories": None}, content)["selected"] is None
    with pytest.raises(FigureRefused, match="Academies is not one"):
        figures.adjust({"categories": ["Academies"]}, saved)
    with pytest.raises(FigureRefused, match="sort"):
        figures.adjust({"order": "Authorised absence"}, saved)
    with pytest.raises(FigureRefused, match="incomplete"):
        figures.adjust({"categories": []}, saved)
    shared = {**saved, "categories": [{**c, "label": "Other"} for c in saved["categories"][:2]]}
    shared["categories"] += saved["categories"][2:]
    assert figures.adjust({"categories": ["other"]}, shared)["selected"] == [28, 39]


async def test_an_edit_of_a_selected_figure_adjusts_it_under_this_runs_source_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = figure()

    class Editor(Model):
        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            self.calls.append(prompt)
            yield AIMessageChunk(content="The figure now shows special schools only.")
            args = json.dumps({"categories": ["Special schools"]})
            part = {"name": "adjustBarFigure", "id": "adj", "index": 0, "args": args}
            yield AIMessageChunk(content="", tool_call_chunks=[part])

    calls: list = []
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Editor(calls))
    activity = {"id": "fig-activity", "activityType": figures.FIGURE_TYPE, "content": saved}
    state = {
        **answer_state(["knowledge-figure"]),
        "analysis": SimpleNamespace(
            question="Only special schools",
            visualization_action="edit",
            visualization_effort="high",
            visualization_data_change=False,
        ),
        # The view's saved source, which was the answer's second, is this run's first.
        "sources": [{**TABLE, "n": 2}],
        "query_results": {},
        "visualization_target": "m1",
        "visualization_context": {"visualization": {"title": "Absence", "activities": [activity]}},
    }
    result = await generation.respond(state, "Answer.", "low", lambda _: None)
    assert [tool["name"] for tool in calls[0]] == ["adjustBarFigure"]
    [made] = result["visualization"]["activities"]
    assert made["id"] == "adj-activity" and made["content"]["selected"] == [50]
    assert made["content"]["source"]["n"] == 1 and result["visualization"]["title"] == "Absence"


async def test_an_edit_with_new_evidence_takes_its_new_figures_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model([]))
    state = {
        **answer_state(["knowledge-figure"]),
        "analysis": SimpleNamespace(
            question="Use 2018/19 instead",
            visualization_action="edit",
            visualization_effort="high",
            visualization_data_change=True,
        ),
        "visualization_target": "m1",
        "visualization_context": {"visualization": {"title": "Absence, 2017/18", "activities": []}},
    }
    result = await generation.respond(state, "Answer.", "low", lambda _: None)
    assert result["visualization"]["title"] == "Overall absence, 2018/19 by School type"


def test_refusal_notes_name_no_internal_tool() -> None:
    import re

    notes = [
        note
        for module in (figures, matrix, generation)
        for note in re.findall(r'FigureRefused\(\s*f?"([^"]*)"', Path(module.__file__).read_text())
    ]
    assert len(notes) > 10
    assert not [
        n
        for n in notes
        if re.search(r"(Bar|Line)Figure|PolicyMatrix|Sandboxed|RunSql|_row|_shown", n)
    ]


def test_a_line_keeps_gaps_and_refuses_too_many_lines_or_a_single_period() -> None:
    from knowledge_assistant.visualizations.figures import line

    two = deepcopy(RESULT)
    two["columns"] += [
        {"name": "prior", "kind": "value", "header": "2017/18", "letter": "H"},
        {"name": "prior_shown", "kind": "shown", "header": "", "letter": "H"},
    ]
    two["rows"] = [
        [*row, value, shown]
        for row, (value, shown) in zip(
            RESULT["rows"], [(4.1, "4.1"), (None, None), (10.2, "10.2")], strict=True
        )
    ]
    call = {"source": 2, "category": "row_group", "values": ["prior", "rate"]}
    content = line(call, [PROSE, TABLE], {"q1": two})
    assert content["lines"][1]["values"] == [None, 5.4899] and content["lines"][1]["cells"] == [
        None,
        "I39",
    ]
    with pytest.raises(FigureRefused, match="incomplete"):
        line({**call, "values": ["rate"]}, [PROSE, TABLE], {"q1": two})
    many = {
        **deepcopy(two),
        "rows": [[f"Group {n}", 1.0, "1", n, "", 2.0, "2"] for n in range(1, 7)],
    }
    with pytest.raises(FigureRefused, match="at most 5 lines"):
        line(call, [PROSE, TABLE], {"q1": many})
    sparse = {
        **deepcopy(two),
        "rows": [[f"Group {n}", 1.0, "1", n, "", None, None] for n in range(1, 3)],
    }
    with pytest.raises(FigureRefused, match="two periods"):
        line(call, [PROSE, TABLE], {"q1": sparse})


class Correcting(Model):
    """A model whose answer names the displayed-text column wrongly, then makes a correction."""

    def __init__(self, calls: list, corrected: dict | None, wrong: dict | None = None) -> None:
        super().__init__(calls)
        self.corrected = corrected
        self.wrong = wrong or {**CALL, "values": ["note"]}
        self.options: list[dict] = []
        self.efforts: list[object] = []

    def bind_tools(self, tools: list, **options: object) -> Self:
        self.options.append(options)
        return super().bind_tools(tools, **options)

    async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
        self.calls.append(prompt)
        yield AIMessageChunk(content="Special schools are highest [2].")
        part = {"name": "showBarFigure", "id": "fig", "index": 0, "args": json.dumps(self.wrong)}
        yield AIMessageChunk(content="", tool_call_chunks=[part])

    async def ainvoke(self, messages: list) -> object:
        from langchain_core.messages import AIMessage

        self.calls.append(messages)
        calls = (
            []
            if self.corrected is None
            else [
                {"name": "showBarFigure", "id": "fix", "args": self.corrected, "type": "tool_call"}
            ]
        )
        return AIMessage(content="Ignored text.", tool_calls=calls)


@pytest.mark.parametrize(
    ("corrected", "status"),
    [(CALL, "ready"), ({**CALL, "values": ["note"]}, "refused"), (None, "refused")],
)
async def test_a_refused_figure_gets_one_correction_turn_with_the_sources_columns(
    monkeypatch: pytest.MonkeyPatch, corrected: dict | None, status: str
) -> None:
    calls: list = []
    model = Correcting(calls, corrected)

    def made(*_: object, **options: object) -> Correcting:
        model.efforts.append(options.get("reasoning_effort"))
        return model

    monkeypatch.setattr(generation, "chat_model", made)
    events: list[dict] = []
    result = await generation.respond(
        answer_state(["knowledge-figure"]), "Answer.", "high", events.append
    )
    [activity] = result["visualization"]["activities"]
    assert activity["id"] == "fig-activity" and activity["content"]["status"] == status
    assert result["answer"] == "Special schools are highest [2]."
    correction = calls[-1]
    assert [message.type for message in correction] == ["system", "human", "ai", "tool"]
    assert "rate (value), rate_shown (displayed text)" in correction[-1].content
    assert "note is not a stored value column" in correction[-1].content
    assert [tool["name"] for tool in calls[-2]] == ["showBarFigure", "showTable"]
    assert model.options[-1]["max_completion_tokens"] == generation.CORRECTION_TOKENS
    assert model.efforts == ["high", "low"]
    assert [e["data"]["type"] for e in events if e["event"] == "protocol"] == ["ACTIVITY_SNAPSHOT"]
    assert not any("Ignored" in e["data"].get("text", "") for e in events if e["event"] == "token")


async def test_a_drawn_figure_has_no_correction_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    model = Correcting(calls, CALL, wrong=CALL)
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: model)
    await generation.respond(answer_state(["knowledge-figure"]), "Answer.", "low", lambda _: None)
    assert len(calls) == 2


async def test_a_failed_correction_call_keeps_the_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    model = Correcting([], CALL)
    model.ainvoke = AsyncMock(side_effect=httpx.ConnectError("provider down"))
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: model)
    result = await generation.respond(
        answer_state(["knowledge-figure"]), "Answer.", "low", lambda _: None
    )
    assert result["visualization"]["activities"][0]["content"]["status"] == "refused"


class Describing(Correcting):
    """A model whose answer describes a figure without calling one."""

    async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
        self.calls.append(prompt)
        yield AIMessageChunk(content="The figure below compares the rates [2].")


@pytest.mark.parametrize(("drawn", "count"), [(CALL, 1), (None, 0)])
async def test_an_answer_without_a_figure_gets_one_figure_turn_holding_its_text(
    monkeypatch: pytest.MonkeyPatch, drawn: dict | None, count: int
) -> None:
    calls: list = []
    model = Describing(calls, drawn)

    def made(*_: object, **options: object) -> Describing:
        model.efforts.append(options.get("reasoning_effort"))
        return model

    monkeypatch.setattr(generation, "chat_model", made)
    events: list[dict] = []
    result = await generation.respond(
        answer_state(["knowledge-figure"]), "Answer.", "high", events.append
    )
    activities = result["visualization"]["activities"] if result.get("visualization") else []
    assert len(activities) == count
    assert result["answer"] == "The figure below compares the rates [2]."
    follow_up = calls[-1]
    assert [message.type for message in follow_up] == ["system", "human"]
    task = json.loads(follow_up[1].content)
    assert task["answer_without_figure"] == "The figure below compares the rates [2]."
    assert [tool["name"] for tool in calls[-2]] == ["showBarFigure", "showTable"]
    assert model.options[-1]["max_completion_tokens"] == generation.CORRECTION_TOKENS
    assert model.efforts == ["high", "low"]
    kinds = [e["event"] for e in events if e["event"] in {"token", "protocol"}]
    # A recovered figure's placeholder follows the prose it belongs to.
    assert kinds == ["token"] + ["protocol"] * count
    assert not any("Ignored" in e["data"].get("text", "") for e in events if e["event"] == "token")
    if count:
        assert activities[0]["id"] == "fix-activity"
        assert activities[0]["content"]["status"] == "ready"


async def test_an_answer_offered_no_figure_tools_has_no_figure_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    model = Describing(calls, CALL)
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: model)
    await generation.respond(answer_state([]), "Answer.", "low", lambda _: None)
    [prompt] = calls
    assert [role for role, _ in prompt] == ["system", "human"]


async def test_figure_recovery_skips_when_evidence_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    model = Describing(calls, CALL)
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: model)
    state = {**answer_state(["knowledge-figure"]), "evidence_supported": False}
    result = await generation.respond(state, "Answer.", "low", lambda _: None)
    assert result["visualization"] is None and len(calls) == 2


async def test_a_refused_recovered_figure_is_discarded_without_a_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    bad = {"source": 2, "category": "row_group", "values": ["note"]}
    model = Describing(calls, bad)
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: model)
    events: list[dict] = []
    result = await generation.respond(
        answer_state(["knowledge-figure"]), "Answer.", "low", events.append
    )
    assert result["visualization"] is None
    assert [e["event"] for e in events if e["event"] in {"token", "protocol"}] == ["token"]


@pytest.mark.parametrize(
    ("html", "prose", "kept"),
    [
        ("<p>Rate [1]</p>", "", [1]),
        ("<p>Rate [1]</p>", "See [2].", [1, 2]),
        ("<p>Rate</p>", "", [1, 2]),
    ],
)
def test_an_interface_keeps_the_sources_it_and_the_prose_mark(
    html: str, prose: str, kept: list[int]
) -> None:
    view = {"activities": [{"activityType": "open-generative-ui", "content": {"html": [html]}}]}
    sources = [{"n": 1}, {"n": 2}]
    assert [source["n"] for source in stream.shown_sources(view, prose, sources)] == kept


def test_the_correction_lists_columns_only_for_a_real_source_number() -> None:
    hidden = deepcopy(RESULT)
    hidden["columns"][1]["hidden"] = True
    assert figures.result_columns({"source": True}, [PROSE, TABLE], {"q1": hidden}) == ""
    listed = figures.result_columns({"source": 2}, [PROSE, TABLE], {"q1": hidden})
    assert "rate (value, hidden)" in listed and "row_group (label)" in listed
