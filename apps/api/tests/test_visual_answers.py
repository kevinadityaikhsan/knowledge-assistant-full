"""Visual answers on Table 1.1 and the UMC passage: binding, checks, design, facts and grounding."""

import copy
import json
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_table_types import MEASURES, UMC, WORKBOOK, table_1_1

from knowledge_assistant.chat import generation
from knowledge_assistant.chat.stream import shown_sources
from knowledge_assistant.decisions import NoulAnswer
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import discovery, queries, structure
from knowledge_assistant.tables.layout import layout
from knowledge_assistant.tables.store import card, workbook
from knowledge_assistant.visualizations import charts, design, statements
from knowledge_assistant.visualizations.models import FigureRefused

OVERALL_2018 = (
    "SELECT _row, school_type, absence_type, value_2018_19 FROM a1 "
    "WHERE absence_type = 'Overall absence' AND _row > 20"
)
TREND = (
    "SELECT _row, school_type, value_2014_15, value_2015_16, value_2016_17, value_2017_18, "
    "value_2018_19 FROM a1 WHERE absence_type = 'Overall absence'"
)
PERCENT_ROWS = "SELECT _row, absence_type, value_2018_19 FROM a1 WHERE row_unit = 'percent'"
YEARS = ["value_2014_15", "value_2015_16", "value_2016_17", "value_2017_18", "value_2018_19"]


# The labels Jev reads as the whole of the other items in these tests.
TOTALS = {"State-funded primary, secondary and special schools", "Overall absence"}


@pytest.fixture(autouse=True)
def total_reader(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    asked: list[dict] = []

    async def decide(payload: dict) -> SimpleNamespace:
        asked.append(payload["state"])
        noul = 0.9 if payload["state"]["item"] in TOTALS else 0.1
        return SimpleNamespace(answers={"total": NoulAnswer(type="noul", noul=noul)})

    monkeypatch.setattr(charts, "decide", SimpleNamespace(ainvoke=decide))
    return asked


@pytest.fixture(scope="module")
def sheet() -> spreadsheets.Sheet:
    return next(
        s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx") if s.name == "Table 1.1"
    )


@pytest.fixture
async def table(sheet: spreadsheets.Sheet, monkeypatch: pytest.MonkeyPatch) -> structure.Table:
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=table_1_1(MEASURES)))
    monkeypatch.setattr(
        structure,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    found = await structure.confirm(layout(sheet), None)
    # The combined block of all three school types is the table's total.
    found.total_rows = {17, 18, 19}
    return found


@pytest.fixture
async def session(table: structure.Table, monkeypatch: pytest.MonkeyPatch):
    offered = {"a1": ({"_id": "doc1", "filename": "Absence.xlsx"}, card(0, table))}
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    found = queries.TableSession(offered)
    yield found
    await found.close()


def view(**fields: object) -> dict:
    return {"views": [{"question": "Overall absence by school type", "task": "compare", **fields}]}


async def draw(
    session: queries.TableSession, call: dict, colors: dict | None = None
) -> tuple[dict, dict]:
    sources: list[dict] = []
    reply, content = await charts.visualize(call, session, {}, sources, colors or {})
    return json.loads(reply), content


def oracle(content: dict, sheet: spreadsheets.Sheet, table: structure.Table) -> None:
    """Every drawn number is its worksheet cell: value, displayed text, row label and period."""
    cells = {cell.coordinate: cell for row in sheet.rows for cell in row}
    rows = {record["_row"]: record for record in structure.records(table)}
    periods = {c.letter: c.period for c in table.columns}
    for drawn in content["views"]:
        spec = drawn["spec"]
        wide = spec["form"] == "line"
        for series in spec["series"]:
            for at, address in enumerate(series["cells"]):
                assert address, "A drawn value has no worksheet cell."
                letter, line = address.rstrip("0123456789"), int(address.lstrip("ABCDEFGHIJ"))
                assert float(cells[address].value) == series["values"][at]
                assert cells[address].text == series["shown"][at]
                label = series["name"] if wide else spec["axis"][at]
                period = spec["axis"][at] if wide else series["period"]
                labels = {str(v).strip() for k, v in rows[line].items() if isinstance(v, str)}
                assert label in labels, f"{label} is not row {line}'s label."
                assert period == periods[letter], f"{address} is not in {period}."


async def test_a_comparison_draws_ranked_bars_from_its_cells_with_a_caption_and_facts(
    session: queries.TableSession, sheet: spreadsheets.Sheet, table: structure.Table
) -> None:
    reply, content = await draw(
        session, view(sql=OVERALL_2018, x="school_type", y=["value_2018_19"])
    )
    [drawn] = content["views"]
    spec = drawn["spec"]
    assert spec["form"] == "bar" and spec["roles"] == ["accent"] * 3
    assert spec["axis"] == [
        "Special schools",
        "State-funded secondary schools",
        "State-funded primary schools",
    ]
    assert spec["series"][0]["shown"] == ["10.1", "5.5", "4.0"]
    assert spec["caption"] | {"source": None} == {
        "measure": "Overall absence",
        "unit": "%",
        "scope": "2018/19",
        "source": None,
        "locator": "Table 1.1",
        "note": "",
    }
    assert spec["title"] == "Overall absence by school type, 2018/19"
    assert reply["facts"]["largest"] == "Special schools"
    assert (
        reply["facts"]["compared_with"]["State-funded primary schools"]
        == "+6.1 percentage points, 2.5 times"
    )
    assert content["state"]["items"] == spec["axis"] and content["state"]["form"] == "bar"
    oracle(content, sheet, table)


def corrupt(content: dict, how: str) -> dict:
    broken = copy.deepcopy(content)
    series = broken["views"][0]["spec"]["series"][0]
    axis = broken["views"][0]["spec"]["axis"]
    if how == "headings swapped":
        axis[0], axis[1] = axis[1], axis[0]
    elif how == "another period's column":
        series["cells"] = [cell.replace("I", "H") for cell in series["cells"]]
    elif how == "percent scaled twice":
        series["values"] = [value * 100 for value in series["values"]]
    elif how == "another row's displayed text":
        series["shown"] = [series["shown"][1], series["shown"][0], series["shown"][2]]
    return broken


@pytest.mark.parametrize(
    "how",
    [
        "headings swapped",
        "another period's column",
        "percent scaled twice",
        "another row's displayed text",
    ],
)
async def test_the_grounding_oracle_fails_on_each_corruption(
    session: queries.TableSession, sheet: spreadsheets.Sheet, table: structure.Table, how: str
) -> None:
    _, content = await draw(session, view(sql=OVERALL_2018, x="school_type", y=["value_2018_19"]))
    with pytest.raises(AssertionError):
        oracle(corrupt(content, how), sheet, table)


async def test_literals_under_stored_column_names_have_no_cells_and_fail_the_oracle(
    session: queries.TableSession, sheet: spreadsheets.Sheet, table: structure.Table
) -> None:
    sql = (
        "SELECT 'Special schools' AS school_type, 10.1 AS value_2018_19 UNION ALL "
        "SELECT 'State-funded primary schools', 4.0"
    )
    _, content = await draw(session, view(sql=sql, x="school_type", y=["value_2018_19"]))
    with pytest.raises(AssertionError, match="no worksheet cell"):
        oracle(content, sheet, table)


async def test_a_trend_over_period_columns_draws_lines_with_the_total_as_a_reference(
    session: queries.TableSession, sheet: spreadsheets.Sheet, table: structure.Table
) -> None:
    call = view(sql=TREND, x="school_type", y=YEARS, task="trend")
    reply, content = await draw(session, call, colors={"Special schools": 3})
    spec = content["views"][0]["spec"]
    assert spec["form"] == "line" and spec["axis"] == [
        "2014/15",
        "2015/16",
        "2016/17",
        "2017/18",
        "2018/19",
    ]
    assert [s["name"] for s in spec["series"]] == [
        "State-funded primary schools",
        "State-funded secondary schools",
        "Special schools",
    ]
    assert [r["name"] for r in spec["references"]] == ["Total"]
    # Primary and secondary end near each other, so the legend names the lines instead.
    assert spec["roles"][2] == "series-4" and spec["end_labels"] is None and spec["legend"]
    assert spec["axis_range"]["min"] <= 4.0 and spec["axis_range"]["max"] >= 10.2
    assert spec["caption"]["scope"] == "2014/15 to 2018/19" and spec["caption"]["unit"] == "%"
    assert reply["facts"]["series"]["Special schools"]["change"] == "+0.7 percentage points"
    oracle(content, sheet, table)


async def test_a_trend_that_skips_a_period_column_is_refused_with_the_missing_column(
    session: queries.TableSession,
) -> None:
    sql = TREND.replace(" value_2016_17,", "")
    call = view(
        sql=sql, x="school_type", y=[y for y in YEARS if y != "value_2016_17"], task="trend"
    )
    with pytest.raises(FigureRefused, match="skips the period columns value_2016_17"):
        await draw(session, call)


async def test_a_breakdown_draws_the_parts_and_finds_the_whole_they_add_up_to(
    session: queries.TableSession,
) -> None:
    sql = (
        "SELECT _row, absence_type, value_2018_19 FROM a1 "
        "WHERE school_type = 'Special schools' AND row_unit = 'percent'"
    )
    reply, content = await draw(
        session, view(sql=sql, x="absence_type", y=["value_2018_19"], task="breakdown")
    )
    spec = content["views"][0]["spec"]
    assert spec["axis"] == ["Authorised absence", "Unauthorised absence"]
    assert reply["facts"]["whole"] == "Overall absence 10.1"
    assert reply["facts"]["share_of_whole"] == {
        "Authorised absence": "77.1%",
        "Unauthorised absence": "22.9%",
    }


async def test_one_item_left_is_refused_with_the_parts_and_peers_the_table_holds(
    session: queries.TableSession,
) -> None:
    sql = OVERALL_2018 + " AND school_type = 'Special schools'"
    with pytest.raises(FigureRefused) as refused:
        await draw(session, view(sql=sql, x="school_type", y=["value_2018_19"]))
    reason = str(refused.value)
    assert "leaves one item, Special schools" in reason
    assert (
        "Overall absence (_row 50), Authorised absence (_row 51), Unauthorised absence (_row 52)"
        in reason
    )
    assert "with Special schools as the focus" in reason


@pytest.mark.parametrize(
    ("sql", "fields", "reason"),
    [
        (
            "SELECT _row, school_type, absence_type, value_2018_19 FROM a1 WHERE _row IN (45, 50)",
            {},
            "count and percent",
        ),
        (OVERALL_2018, {"focus": ["Special school"]}, "Closest: Special schools"),
        (OVERALL_2018, {"y": ["nope"]}, "nope not in the result"),
        ("SELECT * FROM a9", {}, "The query fails"),
        (
            PERCENT_ROWS,
            {"x": "absence_type"},
            "Two items are labelled",
        ),
    ],
)
async def test_calls_the_data_cannot_support_are_refused_with_their_reason(
    session: queries.TableSession, sql: str, fields: dict, reason: str
) -> None:
    call = view(sql=sql, x="school_type", y=["value_2018_19"])
    call["views"][0] |= fields
    with pytest.raises(FigureRefused, match=reason):
        await draw(session, call)


async def test_a_focus_takes_the_accent_and_a_table_form_draws_rows() -> None:
    sources = [{"text": UMC, "document_id": "d1", "filename": "UMC.pdf", "page_start": 1}]
    _, offered = discovery.with_passages([], {}, sources)
    session = queries.TableSession(offered)
    sql = "SELECT _row, application, c_2019 FROM p1"
    try:
        _, focused = await charts.visualize(
            view(sql=sql, x="application", y=["c_2019"], focus=["Consumer"]),
            session,
            {},
            sources,
            {},
        )
        _, share = await charts.visualize(
            view(
                sql="SELECT _row, application, c_2017, c_2018, c_2019 FROM p1",
                x="application",
                y=["c_2017", "c_2018", "c_2019"],
                task="share",
            ),
            session,
            {},
            sources,
            {},
        )
        _, rows = await charts.visualize(
            view(sql=sql, x="application", y=["c_2019"], form="table"), session, {}, sources, {}
        )
    finally:
        await session.close()
    spec = focused["views"][0]["spec"]
    assert spec["roles"] == ["muted", "accent", "muted", "muted"]
    assert spec["axis"][:2] == ["Communication", "Consumer"] and focused["sources"] == [1]
    assert spec["caption"]["unit"] == "%" and spec["caption"]["scope"] == "2019"
    stacked = share["views"][0]["spec"]
    assert stacked["form"] == "stacked" and stacked["references"][0]["name"] == "Total"
    table = rows["views"][0]["spec"]
    assert table["form"] == "table" and table["table"]["rows"][0] == ["Communication", "52.2"]


def test_design_keeps_natural_order_fits_lines_and_splits_flat_lines_into_panels() -> None:
    periods = design.Frame(
        "compare",
        ["2017", "2018", "2019"],
        True,
        [design.Series("Sales", [3, 1, 2], ["3", "1", "2"], [None] * 3)],
        "count",
    )
    assert design.design(periods, {}, "", {})["axis"] == ["2017", "2018", "2019"]
    assert design.fitted([4.0, 10.2]) == {"min": 2.0, "max": 12.0, "step": 2.0}
    flat = design.Frame(
        "trend",
        ["a", "b", "c"],
        True,
        [
            design.Series("Low", [1.0, 1.1, 1.0], ["1.0"] * 3, [None] * 3),
            design.Series("High", [90.0, 91.0, 90.5], ["90"] * 3, [None] * 3),
        ],
        "measure",
    )
    spec = design.design(flat, {}, "", {})
    assert (
        spec["form"] == "line" and spec["multiples"] and spec["height"] == 2 * design.PANEL_HEIGHT
    )


def test_prose_numbers_outside_the_results_facts_question_and_passages_are_listed() -> None:
    content = {
        "views": [{"facts": {"largest": "Special schools", "values": {"Special schools": "10.1"}}}]
    }
    results = {"q1": {"rows": [["Special schools", 10.1274]]}}
    prose = "Special schools had the highest rate, 10.1%, against 3 regions and 12.5% [1]."
    assert statements.untraceable(
        prose, "Chart 2018/19", content, results, [{"text": "three regions: 3"}]
    ) == ["12.5"]


async def test_a_visual_takes_two_turns_and_two_refusals_end_without_a_visual(
    session: queries.TableSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from langchain_core.messages import AIMessageChunk

    good = view(sql=OVERALL_2018, x="school_type", y=["value_2018_19"])
    bad = view(sql="SELECT * FROM a9", x="school_type", y=["value_2018_19"])

    def run(turns: list) -> tuple[list, object]:
        bound: list = []
        replies = iter(turns)

        class Model:
            def bind_tools(self, tools: list, **options: object) -> "Model":
                bound.append([t["name"] if isinstance(t, dict) else t.__name__ for t in tools])
                return self

            def bind(self, **options: object) -> "Model":
                bound.append([])
                return self

            async def astream(self, messages: list):
                seen.append(messages[-1].content)
                yield next(replies)

        monkeypatch.setattr(generation, "chat_model", lambda *a, **k: Model())
        return bound, Model

    seen: list = []

    state = {
        "question": "Chart overall absence",
        "analysis": SimpleNamespace(intent="knowledge", question="Chart overall absence"),
        "sources": [],
        "table_candidates": session.offered,
        "ui_available": True,
    }
    monkeypatch.setattr(generation, "TableSession", lambda _: session)
    monkeypatch.setattr(session, "close", AsyncMock())
    call = {"name": "Visualize", "id": "v1", "args": good}
    bound, _ = run(
        [
            AIMessageChunk(content="", tool_calls=[call]),
            AIMessageChunk(content="Special schools are highest [1]."),
        ]
    )
    result = await generation.respond(state, "Answer.", "low", lambda _: None)
    # The prose turn after the visual has no tools to call.
    assert "Visualize" in bound[0] and bound[1] == []
    assert result["visualization"]["activities"][0]["content"]["views"]
    assert result["visualization"]["activities"][0]["content"]["state"]["untraceable"] == []
    # A prose turn that asks for a tool anyway ends the answer with its visual kept.
    run(
        [
            AIMessageChunk(content="", tool_calls=[call]),
            AIMessageChunk(content="", tool_calls=[{**call, "id": "v4", "name": "RunSql"}]),
        ]
    )
    kept = await generation.respond(state, "Answer.", "low", lambda _: None)
    assert kept["visualization"]["activities"][0]["content"]["views"]
    refused = {"name": "Visualize", "id": "v2", "args": bad}
    bound, _ = run(
        [
            AIMessageChunk(content="", tool_calls=[refused]),
            AIMessageChunk(content="", tool_calls=[{**refused, "id": "v3"}]),
            AIMessageChunk(content="The table holds no such rows."),
        ]
    )
    result = await generation.respond(state, "Answer.", "low", lambda _: None)
    assert result["visualization"] is None
    assert "Visualize" in bound[0] and "Visualize" not in bound[-1]


async def test_a_follow_up_keeps_the_previous_visuals_tables_under_their_aliases(
    table: structure.Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = {**card(0, table), "table": "t5", "worksheet": "Table 9", "title": "By area"}
    document = {"_id": "doc1", "filename": "Absence.xlsx", "tables": [other, card(0, table)]}
    for found in document["tables"]:
        found["embedding"] = [1.0]
    monkeypatch.setattr(
        discovery,
        "documents",
        SimpleNamespace(
            find=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[document]))
        ),
    )
    monkeypatch.setattr(discovery, "embed_query", AsyncMock(return_value=[1.0]))
    drawn = {"tables": [{"alias": "a2", "document_id": "doc1", "table": "t0"}]}
    visual = {"activities": [{"activityType": "knowledge-figure", "content": {"state": drawn}}]}
    state = {
        "space_ids": ["school"],
        "analysis": SimpleNamespace(question="Only special schools"),
        "visualization_context": {"visualization": visual},
    }
    _, offered, _ = await discovery.discover(state)
    assert offered["a2"][1]["table"] == "t0" and offered["a1"][1]["table"] == "t5"
    sources = [{"text": UMC, "document_id": "d1", "filename": "UMC.pdf", "page_start": 1}]
    columns = ["application", "c_2017", "c_2018", "c_2019"]
    kept = [{"alias": "p3", "document_id": "d1", "columns": columns}]
    briefs, tables = discovery.with_passages([], {}, sources, kept)
    assert list(tables) == ["p3"] and briefs[0]["alias"] == "p3"


@pytest.mark.parametrize(("follows", "target"), [(True, "v1"), (False, None)])
async def test_the_latest_visual_carries_over_only_to_a_message_that_follows_it(
    monkeypatch: pytest.MonkeyPatch, follows: bool, target: str | None
) -> None:
    from knowledge_assistant.chat import graph

    found = SimpleNamespace(
        intent="knowledge",
        memory_action="none",
        follows_visual=follows,
        in_scope=True,
        unsafe=False,
    )
    monkeypatch.setattr(graph, "analyze_question", AsyncMock(return_value=found))
    monkeypatch.setattr(graph, "get_stream_writer", lambda: lambda _: None)
    context = {"id": "v1", "root_id": "v1", "visualization": {}, "sources": []}
    result = await graph.analyze({"visualization_context": context})
    assert result.get("visualization_target", "v1") == target
    assert ("visualization_context" in result) is not follows


FIXTURES = Path(__file__).resolve().parents[2] / "web" / "tests"


async def fixtures(session: queries.TableSession) -> dict[str, dict]:
    """The card contents the browser tests draw, each made by the server from real data."""
    sources = [{"text": UMC, "document_id": "d1", "filename": "UMC.pdf", "page_start": 1}]
    _, passages = discovery.with_passages([], {}, sources)
    umc = queries.TableSession(passages)
    tile = "SELECT _row, school_type, value_2017_18, value_2018_19 FROM a1 WHERE _row = 50"
    try:
        made = {
            "visual-bar.json": (
                session,
                view(sql=OVERALL_2018, x="school_type", y=["value_2018_19"]),
            ),
            "visual-line.json": (
                session,
                view(
                    sql=TREND,
                    x="school_type",
                    y=YEARS,
                    task="trend",
                    measure="Overall absence rate",
                ),
            ),
            "visual-passage.json": (
                umc,
                view(
                    sql="SELECT _row, application, c_2017, c_2018, c_2019 FROM p1",
                    x="application",
                    y=["c_2017", "c_2018", "c_2019"],
                    task="share",
                    measure="Share of wafer sales",
                ),
            ),
            "visual-table.json": (
                umc,
                view(
                    sql="SELECT _row, application, c_2019 FROM p1",
                    x="application",
                    y=["c_2019"],
                    form="table",
                ),
            ),
            "visual-overview.json": (
                session,
                {
                    "views": [
                        {
                            **view(sql=tile, x="school_type", y=["value_2017_18", "value_2018_19"])[
                                "views"
                            ][0],
                            "title": "Special schools miss 10.1% of sessions",
                            "measure": "Overall absence rate",
                        },
                        {
                            **view(sql=OVERALL_2018, x="school_type", y=["value_2018_19"])["views"][
                                0
                            ],
                            "title": "Special schools miss the most",
                        },
                    ]
                },
            ),
        }
        found = {}
        for name, (where, call) in made.items():
            drawn_from = list(sources) if where is umc else []
            found[name] = (await charts.visualize(call, where, {}, drawn_from, {}))[1]
        return found
    finally:
        await umc.close()


async def test_the_browser_fixtures_are_what_the_server_draws(
    session: queries.TableSession,
) -> None:
    for name, content in (await fixtures(session)).items():
        if os.environ.get("UPDATE_FIXTURES"):
            (FIXTURES / name).write_text(
                json.dumps(content, indent=2) + "\n", "utf-8", newline="\n"
            )
        assert json.loads((FIXTURES / name).read_text(encoding="utf-8")) == json.loads(
            json.dumps(content)
        )
    overview = json.loads((FIXTURES / "visual-overview.json").read_text(encoding="utf-8"))
    tile = overview["views"][0]["spec"]
    assert tile["form"] == "tile"
    assert tile["tile"] == {
        "label": "Overall absence rate",
        "item": "Special schools",
        "value": "10.1",
        "change": "-0.1 percentage points",
        "against": "2017/18",
    }


async def test_a_total_the_focus_names_is_drawn_as_a_peer_line(
    session: queries.TableSession,
) -> None:
    call = view(sql=TREND, x="school_type", y=YEARS, task="trend", focus=["total"])
    _, content = await draw(session, call)
    spec = content["views"][0]["spec"]
    assert "Total" in [s["name"] for s in spec["series"]] and spec["references"] == []


async def test_values_keep_displayed_precision_and_the_caption_its_rows_shared_label(
    session: queries.TableSession,
) -> None:
    union = (
        "SELECT 'Primary' AS kind, value_2018_19 FROM a1 WHERE _row = 28 "
        "UNION ALL SELECT 'Special', value_2018_19 FROM a1 WHERE _row = 50"
    )
    _, computed = await draw(
        session, view(sql=union, x="kind", y=["value_2018_19"], types={"value_2018_19": "percent"})
    )
    assert computed["views"][0]["spec"]["series"][0]["shown"] == ["10.1", "4.0"]
    unselected = "SELECT _row, school_type, value_2018_19 FROM a1 WHERE _row IN (28, 39, 50)"
    _, stored = await draw(session, view(sql=unselected, x="school_type", y=["value_2018_19"]))
    assert stored["views"][0]["spec"]["caption"]["measure"] == "Overall absence"


@pytest.mark.parametrize("focused", [False, True])
async def test_a_count_equal_to_the_others_sum_is_their_total_unless_asked_about(
    session: queries.TableSession, focused: bool
) -> None:
    combined = "State-funded primary, secondary and special schools"
    sql = "SELECT _row, school_type, value_2018_19 FROM a1 WHERE _row IN (12, 23, 34, 45)"
    call = view(sql=sql, x="school_type", y=["value_2018_19"], focus=[combined] if focused else [])
    _, content = await draw(session, call)
    spec = content["views"][0]["spec"]
    assert (combined in spec["axis"]) is focused
    assert [r["name"] for r in spec["references"]] == ([] if focused else [combined])


async def test_a_refusal_asks_for_one_call_that_follows_an_option(
    session: queries.TableSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from langchain_core.messages import AIMessageChunk

    one = view(
        sql=OVERALL_2018 + " AND school_type = 'Special schools'",
        x="school_type",
        y=["value_2018_19"],
    )
    parts = view(
        sql=PERCENT_ROWS + " AND school_type = 'Special schools'",
        x="absence_type",
        y=["value_2018_19"],
        task="breakdown",
    )
    replies = iter(
        [
            AIMessageChunk(content="", tool_calls=[{"name": "Visualize", "id": "v1", "args": one}]),
            AIMessageChunk(
                content="", tool_calls=[{"name": "Visualize", "id": "v2", "args": parts}]
            ),
            AIMessageChunk(content="Authorised absence makes up most of it."),
        ]
    )
    seen: list = []

    class Model:
        def bind_tools(self, tools: list, **_: object) -> "Model":
            return self

        def bind(self, **_: object) -> "Model":
            return self

        async def astream(self, messages: list):
            seen.append(messages[-1].content)
            yield next(replies)

    monkeypatch.setattr(generation, "chat_model", lambda *a, **k: Model())
    monkeypatch.setattr(generation, "TableSession", lambda _: session)
    monkeypatch.setattr(session, "close", AsyncMock())
    state = {
        "question": "Only special schools",
        "analysis": SimpleNamespace(intent="knowledge", question="Only special schools"),
        "sources": [],
        "table_candidates": session.offered,
        "ui_available": True,
    }
    result = await generation.respond(state, "Answer.", "low", lambda _: None)
    assert seen[1].startswith("Nothing was drawn: The result leaves one item, Special schools.")
    assert seen[1].endswith("Call Visualize once more, following one option.")
    assert result["visualization"]["activities"][0]["content"]["state"]["task"] == "breakdown"


def test_an_axis_ends_on_round_numbers() -> None:
    scale = design.fitted([5.298, 5.208, 5.352, 5.529, 5.49])
    assert (scale["min"], scale["max"]) == (5.1, 5.6)


async def test_the_lowest_items_come_first_when_the_question_asks_for_them(
    session: queries.TableSession,
) -> None:
    drawn = {}
    for lowest in (False, True):
        _, content = await draw(
            session,
            view(sql=OVERALL_2018, x="school_type", y=["value_2018_19"], lowest_first=lowest),
        )
        drawn[lowest] = content["views"][0]["spec"]["series"][0]["values"]
    assert drawn[True] == sorted(drawn[True]) and drawn[False] == drawn[True][::-1]


async def test_a_trend_keeps_its_periods_without_the_row_number(
    session: queries.TableSession,
) -> None:
    years = ["value_2014_15", "value_2015_16", "value_2016_17", "value_2017_18", "value_2018_19"]
    sql = f"SELECT school_type, {', '.join(years)} FROM a1 WHERE _row = 28"
    drawn = view(
        task="trend", sql=sql, x="school_type", y=years, types=dict.fromkeys(years, "percent")
    )
    reply, content = await draw(session, drawn)
    assert content["views"][0]["spec"]["form"] == "line"
    facts = reply["facts"]["series"]
    assert next(iter(facts.values()))["last"].endswith("in 2018/19")


def test_labels_are_drawn_without_footnotes_unless_two_would_read_the_same() -> None:
    def frame(*axis: str) -> design.Frame:
        series = design.Series("Deaths [Note 6]", [1, 2], ["1", "2"], [None, None], "")
        return design.Frame("trend", list(axis), True, [series], "count", focus=[axis[0]])

    marked = frame("2019/20 [Note 10]", "ENGLAND (5)")
    charts._without_footnotes(marked)
    assert (marked.axis, marked.focus) == (["2019/20", "ENGLAND"], ["2019/20"])
    assert marked.series[0].name == "Deaths"
    alike = frame("Room (1)", "Room (2)")
    charts._without_footnotes(alike)
    assert alike.axis == ["Room (1)", "Room (2)"]


async def test_rows_the_sheet_hides_are_drawn_when_the_query_returns_them(
    table: structure.Table, session: queries.TableSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    every = frozenset(range(1, 100))
    monkeypatch.setattr(table, "layout", replace(table.layout, hidden_rows=every))
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    _, content = await draw(session, view(sql=OVERALL_2018, x="school_type", y=["value_2018_19"]))
    assert len(content["views"][0]["spec"]["axis"]) > 1


def test_a_view_keeps_the_sources_the_prose_cites_in_its_order_then_those_it_draws() -> None:
    sources = [{"n": n} for n in range(1, 7)]
    figure = {"activities": [{"activityType": "knowledge-figure", "content": {"sources": [3, 5]}}]}
    kept = shown_sources(figure, "Most [5]. Least [2].", sources)
    assert [source["n"] for source in kept] == [5, 2, 3]


async def test_the_largest_peer_near_the_others_sum_stays_a_bar(total_reader: list[dict]) -> None:
    kinds = ["Falls from a height", "Trapped by something collapsing", "Struck by an object"]
    kinds += [f"Kind {n}" for n in range(12)]
    values = [18.0, 6.0, 4.0, 4.0, 1.0, 1.0, 1.0, *[0.0] * 8]
    shown = [str(int(v)) for v in values]
    series = design.Series("Fatal injuries", values, shown, [None] * len(values))
    frame = design.Frame("compare", kinds, False, [series], "count")
    await charts._sum_reference(frame)
    # The sum reaches 18 within rounding, but Jev reads the label as one more kind of accident.
    assert total_reader == [{"item": "Falls from a height", "others": "; ".join(kinds[1:])}]
    assert frame.references == [] and frame.axis[0] == "Falls from a height"
