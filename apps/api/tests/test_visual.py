"""Visual question binding, deterministic design and the normal answering loop."""

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Self
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from langchain_core.messages import AIMessageChunk

from knowledge_assistant.chat import generation
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import agent, store, structure
from knowledge_assistant.tables.layout import layout
from knowledge_assistant.visualizations import answer, design
from knowledge_assistant.visualizations.models import FigureRefused

WORKBOOK = next((Path(__file__).parents[3] / "evaluation/documents").rglob("*.xlsx"))


@pytest.fixture(scope="module")
def workbook() -> tuple[bytes, dict, dict]:
    sheet = next(
        s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx") if s.name == "Table 1.1"
    )
    table = structure._fallback(layout(sheet))
    table.group_rows = {10, 21, 32, 43}
    table.subtotal_rows = {17, 28, 39, 50}
    table.total_rows = {17}
    return (
        store.database([table]),
        store.card(0, table),
        {"filename": WORKBOOK.name, "_id": ObjectId()},
    )


@pytest.fixture
def query(workbook: tuple[bytes, dict, dict], monkeypatch: pytest.MonkeyPatch) -> dict:
    data, card, doc = workbook
    monkeypatch.setattr(agent.storage, "get_file", AsyncMock(return_value=data))
    return {"a1": (doc, card)}


def call(query: dict) -> dict:
    cols = {column["letter"]: column["name"] for column in query["a1"][1]["columns"]}
    return {
        "question": "Chart overall absence by school type in 2018/19",
        "task": "compare",
        "sql": f"SELECT _row, {cols['B']} AS school, {cols['D']} AS measure, {cols['I']} AS rate "
        "FROM a1 WHERE _row IN (28,39,50)",
        "x": "school",
        "y": ["rate"],
        "focus": ["Special schools"],
    }


async def draw(arguments: dict, query: dict) -> dict:
    session = agent.TableSession(query)
    try:
        return await answer.visualize(arguments, session, [], arguments.get("question", "Overview"))
    finally:
        await session.close()


def test_visualize_contract_is_small() -> None:
    assert answer.TOOL["parameters"]["type"] == "object"
    assert len(json.dumps(answer.TOOL, separators=(",", ":"))) < 3000


async def test_visual_query_binds_displayed_values_cells_and_the_rank_to_the_same_rows(
    query: dict,
) -> None:
    [view] = (await draw(call(query), query))["views"]
    assert view["form"] == "bar"
    assert view["items"][0] == "Special schools"
    assert [point["cell"] for point in view["series"][0]["points"]] == ["I50", "I39", "I28"]
    assert [point["shown"] for point in view["series"][0]["points"]] == ["10.1", "5.5", "4.0"]
    assert view["series"][0]["points"][0]["emphasis"]
    assert view["facts"][0]["focus"][0]["comparisons"][-1]["difference"] == 6.1
    assert view["state"]["tables"][0]["alias"] == "a1"
    assert "Overall absence (percent)" in view["caption"]


@pytest.mark.parametrize(
    ("operation", "reason"),
    [
        ("literal", "actual source columns"),
        ("wrong_period", "Requested periods"),
        ("double_scale", "actual source columns"),
        ("mixed", "count, percent"),
        ("one_item", "leaves Special schools only"),
        ("swapped_heading", "axis"),
    ],
)
async def test_a_declared_result_has_to_support_its_visual(
    query: dict, operation: str, reason: str
) -> None:
    args = call(query)
    cols = {column["letter"]: column["name"] for column in query["a1"][1]["columns"]}
    replacements = {
        "literal": (f"{cols['I']} AS rate", "10.1 AS rate"),
        "wrong_period": (f"{cols['I']} AS rate", f"{cols['H']} AS rate"),
        "double_scale": (f"{cols['I']} AS rate", f"100 * {cols['I']} AS rate"),
        "mixed": ("_row IN (28,39,50)", "_row IN (12,39,50)"),
        "one_item": ("_row IN (28,39,50)", "_row = 50"),
        "swapped_heading": (
            f"{cols['B']} AS school, {cols['D']} AS measure, {cols['I']} AS rate",
            f"{cols['I']} AS school, {cols['D']} AS measure, {cols['B']} AS rate",
        ),
    }
    args["sql"] = args["sql"].replace(*replacements[operation])
    with pytest.raises(FigureRefused, match=reason):
        await draw(args, query)


async def test_breakdown_of_one_school_uses_its_whole_and_parts(query: dict) -> None:
    args = call(query)
    cols = {column["letter"]: column["name"] for column in query["a1"][1]["columns"]}
    args.update(
        question="Show the parts of absence for special schools in 2018/19",
        task="breakdown",
        x="measure",
        sql=f"SELECT _row, {cols['B']} AS school, {cols['D']} AS measure, {cols['I']} AS rate "
        "FROM a1 WHERE _row IN (50,51,52)",
    )
    [view] = (await draw(args, query))["views"]
    assert view["items"] == ["Authorised absence", "Unauthorised absence"]
    assert view["reference"]["value"] == 10.1
    assert [point["shown"] for point in view["series"][0]["points"]] == ["7.8", "2.3"]
    args["form"] = "table"
    [table] = (await draw(args, query))["views"]
    assert table["form"] == "table" and table["items"][-2:] == view["items"]


async def test_overview_stat_can_use_a_whole_and_names_the_change_period(query: dict) -> None:
    cols = {column["letter"]: column["name"] for column in query["a1"][1]["columns"]}
    stat = {
        "question": "Overall absence in 2018/19",
        "task": "compare",
        "sql": f"SELECT _row, {cols['H']} AS prev, {cols['I']} AS latest FROM a1 WHERE _row = 17",
        "y": ["latest", "prev"],
    }
    dashboard = await draw({"views": [stat, call(query)]}, query)
    first, second = dashboard["views"]
    assert dashboard["state"] == {"task": "overview"}
    assert first["form"] == "stat" and second["form"] == "bar"
    assert first["stat_change"] == {"period": "2017/18", "value": -0.1}


def test_a_trend_uses_a_fitted_axis_and_keeps_the_most_recent_change() -> None:
    line = {
        "name": "Rate",
        "unit": "percent",
        "points": [
            {"value": value, "shown": str(value), "cell": None} for value in [4.7, 5.1, 4.9]
        ],
    }
    view = design.design(
        "trend", None, ["2021", "2022", "2023"], [line], [], ordered=True, periods=True
    )
    assert 4 < view["axis"]["min"] < 4.7 and 5.1 < view["axis"]["max"] < 5.5
    assert design.facts(view, "trend", [], None)[0]["latest_change"] == -0.2


async def test_one_visualize_call_precedes_the_prose_in_two_model_turns(
    query: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    turns = [
        AIMessageChunk(
            content="Draft", tool_calls=[{"name": "Visualize", "id": "visual", "args": call(query)}]
        ),
        AIMessageChunk(content="Special schools had the highest absence rate."),
    ]
    prompts = []

    class Model:
        def bind_tools(self, tools: list, **_: object) -> Self:
            assert [tool["name"] for tool in tools if isinstance(tool, dict)] == ["Visualize"]
            return self

        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            prompts.append(list(prompt))
            yield turns.pop(0)

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model())
    request = {
        "question": "Chart absence",
        "analysis": SimpleNamespace(question="Chart absence", intent="knowledge"),
        "table_candidates": query,
        "ui_available": True,
    }
    events = []
    result = await generation.respond(request, "Answer.", "low", events.append)
    assert len(prompts) == 2 and "10.1" in prompts[1][-1].content
    assert result["answer"] == "Special schools had the highest absence rate."
    assert [event["data"]["text"] for event in events if event["event"] == "token"] == [
        result["answer"]
    ]
    assert result["visualization"]["activities"][0]["content"]["views"][0]["form"] == "bar"


@pytest.mark.parametrize(
    ("question", "case"),
    [
        ("Show only special schools and sort largest first.", "edit"),
        ("Tampilkan hanya sekolah luar biasa, urutkan dari yang terbesar.", "edit"),
        ("Show only special schools.", "no_sort"),
        ("Show only special schools and sort largest first.", "no_previous"),
        ("Show only special schools and sort largest first.", "hidden_part"),
        ("Show only special schools and sort largest first.", "coincidental_sum"),
    ],
)
async def test_a_ranked_single_item_edit_breaks_down_the_saved_comparison_then_reuses_its_rows(
    question: str, case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheet = next(
        s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx") if s.name == "Table 1.1"
    )
    table = structure._fallback(layout(sheet))
    table.group_rows = {10, 21, 32, 43}
    if case == "hidden_part":
        table.layout = replace(table.layout, hidden_rows=table.layout.hidden_rows | {52})
    if case == "coincidental_sum":
        table.layout.rows[52]["F"] = replace(table.layout.rows[52]["F"], value=1.0)
    monkeypatch.setattr(agent.storage, "get_file", AsyncMock(return_value=store.database([table])))
    query = {"a1": ({"filename": WORKBOOK.name, "_id": ObjectId()}, store.card(0, table))}
    args = call(query)
    [previous] = (await draw(args, query))["views"]
    args["sql"] = args["sql"].replace("_row IN (28,39,50)", "_row = 50")
    prompts = []

    class Model:
        def bind_tools(self, _: list, **_options: object) -> Self:
            return self

        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            prompts.append(list(prompt))
            if len(prompt) == 2:
                yield AIMessageChunk(
                    content="", tool_calls=[{"name": "Visualize", "id": "edit", "args": args}]
                )
            else:
                yield AIMessageChunk(content="The visual shows both components.")

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model())
    request = {
        "question": question,
        "analysis": SimpleNamespace(question=question, intent="knowledge"),
        "table_candidates": query,
        "ui_available": True,
        "current_visual": [] if case == "no_previous" else [previous["state"]],
    }
    result = await generation.respond(request, "Answer.", "low", lambda _: None)
    if case != "edit":
        assert result["visualization"] is None
        assert "leaves Special schools only" in prompts[1][-1].content
        return
    assert result["visualization"] is not None
    [view] = result["visualization"]["activities"][0]["content"]["views"]
    assert len(prompts) == 2
    assert view["state"]["task"] == "breakdown"
    assert view["state"]["focus"] == ["Special schools"]
    assert view["reference"] == {
        "name": "Overall absence",
        "value": 10.1,
        "shown": "10.1",
        "cell": "I50",
        "item_cell": "D50",
        "labels": ["Overall absence"],
    }
    assert view["items"] == ["Authorised absence", "Unauthorised absence"]
    assert [point["cell"] for point in view["series"][0]["points"]] == ["I51", "I52"]
    assert len(result["sources"]) == 1

    args = {key: view["state"][key] for key in ("question", "sql", "focus", "x", "y")}
    args["task"] = "table"
    request.update(question="Show it as a table.", current_visual=[view["state"]])
    result = await generation.respond(request, "Answer.", "low", lambda _: None)
    [shown] = result["visualization"]["activities"][0]["content"]["views"]
    assert shown["form"] == "table"
    assert shown["items"] == ["Overall absence", *view["items"]]
    assert [point["cell"] for point in shown["series"][0]["points"]] == ["I50", "I51", "I52"]
