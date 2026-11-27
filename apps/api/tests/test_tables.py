"""Spreadsheet tables from layout to the query loop, on the public absence workbook."""

import asyncio
import io
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import bson
import duckdb
import pytest
from bson import ObjectId
from langchain_core.messages import AIMessage
from openpyxl import Workbook
from openpyxl.utils.cell import get_column_letter
from openpyxl.worksheet.table import Table as ExcelTable

from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.documents.spreadsheets import is_number
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.tables import agent, compare, sandbox, store, structure
from knowledge_assistant.tables.layout import (
    CONTEXT_CHARS,
    context,
    layout,
    position,
    promoted,
    reads_as_text,
)
from knowledge_assistant.tables.regions import regions as table_regions
from knowledge_assistant.tables.store import card, database
from knowledge_assistant.tables.structure import Column, Table, derived, records

WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)


@pytest.fixture(scope="module")
def sheets() -> dict[str, spreadsheets.Sheet]:
    return {s.name: s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")}


def regions(sheets: dict) -> Table:
    """Table 9 as a confirmed structure describes it, with region rows heading their authorities."""
    found = layout(sheets["Table 9"])
    columns = [
        Column(c.letter, c.name, c.header, "label" if c.letter == "C" else c.kind, c.unit)
        for c in derived(found)
    ]
    groups = {row for row, cells in found.rows.items() if "B" not in cells and row > 11}
    return Table(found, "Table 9", "", columns, groups, {11}, groups)


def test_the_layout_reads_headers_labels_headings_and_notes(sheets: dict) -> None:
    table9 = layout(sheets["Table 9"])
    assert table9.header_rows == [7, 8, 9] and len(table9.rows) == 164
    assert table9.values["F"] == (
        "State-funded primary schools / Percentage of sessions missed (2): / Overall absence"
    )
    assert {"B", "D"} <= set(table9.labels)
    assert any("2017/18" in note for note in table9.notes)
    table1 = layout(sheets["Table 1.1"])
    assert table1.headings[10] == {"B": "State-funded primary, secondary and special schools"}
    assert table1.values["I"] == "Six half terms / 2018/19"


def test_rows_carry_their_headings_and_keep_displayed_values(sheets: dict) -> None:
    found = layout(sheets["Table 1.1"])
    table = Table(found, "Table 1.1", "", derived(found), set(), set(), set())
    names = {c.letter: c.name for c in table.columns}
    row = next(r for r in records(table) if r["_row"] == 50)
    assert row[names["B"]] == "Special schools"
    assert row[names["D"]] == "Overall absence"
    assert row[names["E"]] == pytest.approx(9.4, abs=0.05) and row[names["E"] + "_shown"] == "9.4"


def test_sql_answers_grouped_and_ranked_questions_from_the_stored_table(sheets: dict) -> None:
    table = regions(sheets)
    names = {c.letter: c.name for c in table.columns}
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([table]), "t0")})
    try:
        pct, name = names["AE"], names["D"]
        counted = workspace.run(
            f"SELECT row_group, count(*) AS n FROM a1 WHERE row_kind = 'data' "
            f'AND CAST("{pct}_shown" AS DOUBLE) >= 13 GROUP BY row_group ORDER BY n DESC, row_group'
        )
        # Group labels keep the sheet's footnote markers as the card lists them.
        assert counted["rows"][:2] == [["NORTH EAST (5)", 4], ["YORKSHIRE AND THE HUMBER (5)", 4]]
        top = workspace.run(
            f'SELECT "{name}", "{pct}_shown" FROM a1 WHERE row_group = \'NORTH EAST (5)\' '
            f"AND row_kind = 'data' ORDER BY \"{pct}\" DESC LIMIT 3"
        )
        assert top["rows"] == [
            ["Middlesbrough", "16.1"],
            ["Sunderland", "13.9"],
            ["Hartlepool", "13.8"],
        ]
    finally:
        workspace.close()


@pytest.mark.parametrize(
    "sql",
    [
        "DROP VIEW a1",
        "SELECT 1; SELECT 2",
        "SELECT * FROM read_csv('C:/Windows/win.ini')",
        "COPY (SELECT 1) TO 'out.csv'",
        "SET enable_external_access = true",
    ],
)
def test_the_sandbox_runs_one_select_and_reads_no_file(sheets: dict, sql: str) -> None:
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([regions(sheets)]), "t0")})
    try:
        with pytest.raises(sandbox.QueryError):
            workspace.run(sql)
    finally:
        workspace.close()


async def test_closing_during_a_query_stops_it_and_keeps_the_cancellation(sheets: dict) -> None:
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([regions(sheets)]), "t0")})
    running = asyncio.create_task(
        asyncio.to_thread(workspace.run, "SELECT count(*) FROM range(100000000000)")
    )
    await asyncio.sleep(0.3)
    await asyncio.to_thread(workspace.close)
    # The interrupted query reports its stop, and the connection is closed rather than in use.
    with pytest.raises(sandbox.QueryError):
        await running
    with pytest.raises(duckdb.ConnectionException):
        workspace.connection.execute("SELECT 1")


async def test_cancelling_a_table_answer_mid_query_propagates_the_cancellation(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    offered = {"a1": ({"_id": ObjectId(), "filename": "Absence.xlsx"}, card(0, table))}
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([table]), "t0")})
    started = asyncio.Event()

    async def loop(question: str, offered: dict, workspace: object, results: dict) -> tuple:
        started.set()
        await asyncio.to_thread(workspace.run, "SELECT count(*) FROM range(100000000000)")
        return [], False

    monkeypatch.setattr(agent, "_loop", loop)
    monkeypatch.setattr(agent, "candidates", AsyncMock(return_value=list(offered.values())))
    monkeypatch.setattr(agent.storage, "get_file", AsyncMock(return_value=b""))
    monkeypatch.setattr(agent, "Workspace", lambda sources: workspace)
    found = [offered["a1"][0] | {"tables": [offered["a1"][1]]}]
    monkeypatch.setattr(
        agent.documents,
        "find",
        lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=found)),
    )
    state = {"analysis": SimpleNamespace(question="How many?"), "space_ids": ["s"]}
    task = asyncio.create_task(agent.enrich(state, []))
    await started.wait()
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(duckdb.ConnectionException):
        workspace.connection.execute("SELECT 1")


def test_a_query_that_runs_too_long_is_stopped(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "SECONDS", 0.2)
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([regions(sheets)]), "t0")})
    try:
        with pytest.raises(sandbox.QueryError, match="longer than"):
            workspace.run("SELECT count(*) FROM range(100000000000)")
    finally:
        workspace.close()


async def test_a_structure_that_misses_columns_gets_one_correction_then_header_names(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = layout(sheets["Table 6"])
    wrong = structure.Structure(
        title="Table 6",
        description="",
        columns=[],
        header_rows=[],
        group_rows=[],
        total_rows=[],
        subtotal_rows=[],
    )
    calls = AsyncMock(return_value=wrong)
    model = SimpleNamespace(ainvoke=calls)
    monkeypatch.setattr(
        structure,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    table = await structure.confirm(found, None)
    assert calls.await_count == 2
    assert "previous_error" in calls.await_args_list[1].args[0][1][1]
    assert [c.name for c in table.columns] == [c.name for c in derived(found)]


async def test_the_query_loop_turns_each_query_that_ran_into_a_cited_source(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    found = card(0, table)
    document = {
        "_id": ObjectId(),
        "filename": "Absence.xlsx",
        "tables": [{**found, "embedding": [1.0]}],
    }
    pct = {c.letter: c.name for c in table.columns}["AE"]
    replies = iter(
        [
            AIMessage(
                "", tool_calls=[{"name": "DescribeTable", "args": {"alias": "a1"}, "id": "d"}]
            ),
            AIMessage(
                "", tool_calls=[{"name": "RunSql", "args": {"sql": "SELECT nope"}, "id": "e"}]
            ),
            AIMessage(
                "",
                tool_calls=[
                    {
                        "name": "RunSql",
                        "args": {
                            "sql": f"SELECT max(\"{pct}\") AS top FROM a1 WHERE row_kind = 'data'"
                        },
                        "id": "q",
                    }
                ],
            ),
            AIMessage("The evidence is complete."),
        ]
    )
    seen = []

    async def reply(messages: list) -> AIMessage:
        seen.append(messages[-1])
        return next(replies)

    monkeypatch.setattr(
        agent,
        "chat_model",
        lambda _: SimpleNamespace(bind_tools=lambda *a, **k: SimpleNamespace(ainvoke=reply)),
    )
    monkeypatch.setattr(
        agent,
        "documents",
        SimpleNamespace(
            find=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[document]))
        ),
    )
    monkeypatch.setattr(agent, "embed_query", AsyncMock(return_value=[1.0]))
    monkeypatch.setattr(agent.storage, "get_file", AsyncMock(return_value=database([table])))
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Highest rate?")}
    added, error, _ = await agent.enrich(state, [{"text": "passage"}])
    assert error is None
    assert "embedding" not in seen[1].content and "LA Code" in seen[1].content
    assert seen[2].content.startswith("Error:")
    assert [s.get("worksheet") for s in added] == ["Table 9", None]
    # The source cites the table with the notes it quotes.
    assert added[0]["cell_range"] == table.layout.source_range == "A7:AE193"
    assert "16.07" in added[0]["text"]


async def test_no_spreadsheet_in_scope_costs_no_model_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        agent,
        "documents",
        SimpleNamespace(find=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[]))),
    )
    monkeypatch.setattr(agent, "chat_model", lambda _: pytest.fail("No model call expected"))
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Who approves?")}
    assert await agent.enrich(state, [{"text": "passage"}]) == ([{"text": "passage"}], None, {})


async def test_an_unreadable_tables_file_becomes_a_stated_error(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    document = {"_id": ObjectId(), "filename": "Absence.xlsx", "tables": [card(0, table)]}
    document["tables"][0]["embedding"] = [1.0]
    monkeypatch.setattr(
        agent,
        "documents",
        SimpleNamespace(
            find=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[document]))
        ),
    )
    monkeypatch.setattr(agent, "embed_query", AsyncMock(return_value=[1.0]))
    monkeypatch.setattr(agent.storage, "get_file", AsyncMock(return_value=b"not a database"))
    monkeypatch.setattr(agent, "chat_model", lambda _: pytest.fail("No model call expected"))
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Highest rate?")}
    added, error, _ = await agent.enrich(state, [{"text": "passage"}])
    assert added == [{"text": "passage"}] and error.startswith("The spreadsheet tables")


def grid(rows: list[list[object]], name: str = "Sheet") -> spreadsheets.Sheet:
    """A sheet from values by row starting at A1, where None leaves a cell empty."""
    return spreadsheets.Sheet(
        name,
        1,
        [
            [
                spreadsheets.Cell(f"{get_column_letter(c)}{r}", value, str(value))
                for c, value in enumerate(row, 1)
                if value is not None
            ]
            for r, row in enumerate(rows, 1)
        ],
    )


def test_a_value_column_confirmed_as_a_label_keeps_every_value_in_its_column() -> None:
    sheet = grid(
        [["Name", "Sales", "Year", "Profit"], ["North", 100.5, 2024, 7], ["South", 80, 2023, 5]]
    )
    found = layout(sheet)
    columns = [
        Column(c.letter, c.name, c.header, "label" if c.letter == "C" else c.kind, c.unit)
        for c in derived(found)
    ]
    table = Table(found, "", "", columns, set(), set(), set())
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([table]), "t0")})
    try:
        result = workspace.run("SELECT name, sales, year, profit FROM a1 ORDER BY _row")
    finally:
        workspace.close()
    assert result["rows"] == [["North", 100.5, "2024", 7.0], ["South", 80.0, "2023", 5.0]]


def test_csv_numbers_make_a_table_and_codes_stay_text() -> None:
    sheet = spreadsheets.read(b"Code,Region,Pupils\n007,North,1200\n008,South,950.5\n", "csv")[0]
    found = layout(sheet)
    assert found is not None and list(found.values) == ["C"] and "A" in found.labels
    rows = records(Table(found, "", "", derived(found), set(), set(), set()))
    assert [(r["code"], r["pupils"]) for r in rows] == [("007", 1200.0), ("008", 950.5)]


def test_a_sheet_whose_numbers_are_outnumbered_by_words_has_no_table() -> None:
    assert layout(grid([["Note"], [1], ["n/a"], ["n/a"], ["n/a"], [2]])) is None


def test_excel_error_cells_are_not_numbers() -> None:
    error = spreadsheets.Cell("B2", 7, "[#DIV/0!]", error="#DIV/0!")
    nan = spreadsheets.Cell("B3", float("nan"), "nan")
    assert not is_number(error) and not is_number(nan)
    assert is_number(spreadsheets.Cell("B4", 7, "7"))


def test_a_large_sheet_is_laid_out_in_linear_time() -> None:
    sheet = grid([["Region", *range(2000, 2030)], *[[f"R{i}", *range(30)] for i in range(2000)]])
    started = time.perf_counter()
    found = layout(sheet)
    assert found is not None and len(found.rows) >= 2000
    assert time.perf_counter() - started < 5


async def test_header_rows_written_as_numbers_become_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = layout(grid([["Region", 2019, 2020], ["North", 5, 6], ["South", 7, 8]]))
    assert sorted(found.rows) == [1, 2, 3]
    confirmed = structure.Structure(
        title="Sales",
        description="",
        columns=[
            structure.ColumnRole(letter="A", name="region", kind="label", unit=""),
            structure.ColumnRole(letter="B", name="sales_2019", kind="value", unit="count"),
            structure.ColumnRole(letter="C", name="sales_2020", kind="value", unit="count"),
        ],
        header_rows=[1],
        group_rows=[],
        total_rows=[],
        subtotal_rows=[],
    )
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=confirmed))
    monkeypatch.setattr(
        structure,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    table = await structure.confirm(found, None)
    assert [c.header for c in table.columns] == ["Region", "2019", "2020"]
    assert [r["region"] for r in records(table)] == ["North", "South"]


def test_group_headings_name_their_rows_and_a_total_belongs_to_no_group() -> None:
    found = layout(
        grid([["Area", "Pupils"], ["NORTH", None], ["Leeds", 5], ["York", 3], ["Total", 8]])
    )
    table = Table(found, "", "", derived(found), {2}, {5}, set())
    rows = {r["area"]: (r["row_group"], r["row_kind"]) for r in records(table)}
    assert rows == {
        "Leeds": ("NORTH", "data"),
        "York": ("NORTH", "data"),
        "Total": (None, "total"),
    }


@pytest.mark.parametrize(
    ("question", "name", "named"),
    [
        ("In Table 9 of the workbook, which region?", "Table 9", True),
        ("In Table 1.1 of the workbook", "Table 1", False),
        ("In Table 10 of the workbook", "Table 1", False),
        ("What does a value mean?", "A", False),
        ("Anything at all", "", False),
    ],
)
def test_a_question_names_a_worksheet_only_as_a_whole(
    question: str, name: str, named: bool
) -> None:
    assert agent.names(question, name) is named


def test_citations_follow_the_tables_duckdb_finds_in_the_query(sheets: dict) -> None:
    data = database([regions(sheets), regions(sheets)])
    workspace = sandbox.Workspace(
        {"a1": sandbox.Source(data, "t0"), "a2": sandbox.Source(data, "t1")}
    )
    try:
        assert workspace.run("SELECT count(*) FROM A1")["tables"] == ["a1"]
        literal = "SELECT count(*) FROM a1 WHERE row_group = 'a2' -- a2"
        assert workspace.run(literal)["tables"] == ["a1"]
        joined = "SELECT count(*) FROM a1 JOIN a2 USING (row_group, row_kind)"
        assert workspace.run(joined)["tables"] == ["a1", "a2"]
        named = "WITH a2 AS (SELECT * FROM a1) SELECT count(*) FROM a2"
        assert workspace.run(named)["tables"] == ["a1"]
        # Scope, shadowing and schema names are DuckDB's own binding, and an empty count cites.
        scoped = {
            "WITH a1 AS (SELECT * FROM a1) SELECT count(*) FROM a1": ["a1"],
            "WITH a1 AS (SELECT 1 AS x) SELECT count(*) FROM main.a1": ["a1"],
            "WITH a1 AS (SELECT * FROM a2) SELECT count(*) FROM main.a1": ["a1"],
            "WITH c1 AS (SELECT * FROM a1), a1 AS (SELECT * FROM a2) SELECT count(*) FROM c1": [
                "a1"
            ],
            "SELECT row_group FROM a1 UNION ALL "
            "(WITH a1 AS (SELECT * FROM a2) SELECT row_group FROM a1)": ["a1", "a2"],
            "SELECT count(*) FROM a1 WHERE row_group IN "
            "(WITH a1 AS (SELECT * FROM a2) SELECT row_group FROM a1)": ["a1", "a2"],
            "WITH x AS (WITH a1 AS (SELECT * FROM a2) SELECT * FROM a1) "
            "SELECT count(*) FROM a1 JOIN x USING (row_group, row_kind)": ["a1", "a2"],
            "SELECT count(*) FROM a1 WHERE _row > 1000000": ["a1"],
        }
        for sql, tables in scoped.items():
            assert workspace.run(sql)["tables"] == tables, sql
        with pytest.raises(sandbox.QueryError):
            workspace.run("SELECT missing_column FROM a1")
        with pytest.raises(sandbox.QueryError):
            workspace.run("SELECT * FROM f0.t1")
        databases = workspace.run("SELECT path FROM duckdb_databases() WHERE path IS NOT NULL")
        assert databases["rows"] == []
        result = workspace.run("SELECT 'nan'::DOUBLE AS n, repeat('x', 5000) AS t")
        assert result["rows"][0][0] is None
        assert len(result["rows"][0][1]) == sandbox.MAX_TEXT + 1
    finally:
        workspace.close()


async def test_tool_calls_are_checked_and_unreadable_ones_answered(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    offered = {"a1": ({"_id": ObjectId(), "filename": "Absence.xlsx"}, card(0, table))}
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([table]), "t0")})
    unreadable = {"name": "RunSql", "args": "{", "id": "z", "error": "bad"}
    replies = iter(
        [
            AIMessage(
                "", tool_calls=[{"name": "describe_table", "args": {"alias": "a1"}, "id": "x"}]
            ),
            AIMessage("", tool_calls=[{"name": "RunSql", "args": {"sql": 5}, "id": "y"}]),
            AIMessage("", invalid_tool_calls=[{**unreadable, "type": "invalid_tool_call"}]),
            AIMessage("Done."),
        ]
    )
    sent = []

    async def reply(messages: list) -> AIMessage:
        sent.append(list(messages))
        return next(replies)

    monkeypatch.setattr(
        agent,
        "chat_model",
        lambda _: SimpleNamespace(bind_tools=lambda *a, **k: SimpleNamespace(ainvoke=reply)),
    )
    try:
        sources, all_failed = await agent._loop("Highest rate?", offered, workspace, {})
    finally:
        workspace.close()
    answers = [m for m in sent[-1] if m.type == "tool"]
    assert [m.tool_call_id for m in answers] == ["x", "y", "z"]
    assert all(m.content.startswith("Error:") for m in answers)
    assert sources == [] and all_failed


async def test_a_direct_projection_becomes_a_typed_result_its_source_names(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    names = {c.letter: c.name for c in table.columns}
    offered = {"a1": ({"_id": ObjectId(), "filename": "Absence.xlsx"}, card(0, table))}
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([table]), "t0")})
    plain = f'SELECT "{names["D"]}" AS area, "{names["AE"]}", "{names["AE"]}_shown", _row FROM a1'
    grouped = "SELECT row_group, count(*) AS n FROM a1 GROUP BY row_group"
    calls = [
        {"name": "RunSql", "args": {"sql": f"{plain} WHERE row_kind = 'data' LIMIT 2"}, "id": "x"},
        {"name": "RunSql", "args": {"sql": grouped}, "id": "y"},
    ]
    replies = iter([AIMessage("", tool_calls=calls), AIMessage("Done.")])
    sent: list = []

    async def reply(messages: list) -> AIMessage:
        sent.append(list(messages))
        return next(replies)

    monkeypatch.setattr(
        agent,
        "chat_model",
        lambda _: SimpleNamespace(bind_tools=lambda *a, **k: SimpleNamespace(ainvoke=reply)),
    )
    results: dict = {}
    try:
        sources, _ = await agent._loop("Highest rate?", offered, workspace, results)
    finally:
        workspace.close()
    [key] = results
    assert [source.get("result_key") for source in sources] == [key, None]
    found = results[key]
    assert [(c["name"], c["kind"], c["letter"]) for c in found["columns"]] == [
        ("area", "label", "D"),
        (names["AE"], "value", "AE"),
        (f"{names['AE']}_shown", "shown", "AE"),
        ("_row", "row", None),
    ]
    assert found["limit"] == 2 and set(found["row_meta"]) == {str(r[3]) for r in found["rows"]}
    assert all("projection" not in m.content for m in sent[-1] if m.type == "tool")


async def test_an_embedding_timeout_becomes_a_stated_error(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = {"_id": ObjectId(), "filename": "Absence.xlsx", "tables": [card(0, regions(sheets))]}
    monkeypatch.setattr(
        agent,
        "documents",
        SimpleNamespace(
            find=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[document]))
        ),
    )
    monkeypatch.setattr(agent, "embed_query", AsyncMock(side_effect=TimeoutError()))
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Highest rate?")}
    assert await agent.enrich(state, []) == ([], agent.UNAVAILABLE, {})


async def test_a_presentation_edit_of_a_view_asks_no_table_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from knowledge_assistant.chat import graph

    monkeypatch.setattr(graph, "enrich", AsyncMock(side_effect=AssertionError("no table step")))
    state = {
        "analysis": SimpleNamespace(visualization_data_change=False),
        "visualization_target": "view",
        "visualization_context": {"sources": [{"text": "view source"}]},
        "sources": [{"text": "view source"}],
    }
    assert await graph.table_reasoning(state) == {"table_error": None}


@pytest.mark.parametrize(
    ("question", "sources", "queried"),
    [
        ("Absence by region", [{"document_id": "d1", "worksheet": "Table 9"}], True),
        ("Which region is Darlington in?", [{"text": "policy"}], True),
        ("Which tables are listed?", [{"document_id": "d1", "worksheet": "Index"}], False),
        ("What does the policy say?", [{"text": "policy"}], False),
    ],
)
async def test_a_retry_queries_tables_it_found_or_the_question_names(
    monkeypatch: pytest.MonkeyPatch, question: str, sources: list[dict], queried: bool
) -> None:
    from knowledge_assistant.chat import graph

    card = {"worksheet": "Table 9", "title": "Absence by local authority", "values": ["darlington"]}
    found = SimpleNamespace(to_list=AsyncMock(return_value=[{"_id": "d1", "tables": [card]}]))
    monkeypatch.setattr(agent, "documents", SimpleNamespace(find=lambda *a, **k: found))
    enrich = AsyncMock(return_value=([{"text": "rows"}], None, {}))
    monkeypatch.setattr(graph, "enrich", enrich)
    analysis = SimpleNamespace(table_data=False, visualization_data_change=True, question=question)
    state = {"analysis": analysis, "sources": sources, "space_ids": ["school"]}
    assert await graph.table_reasoning({**state, "retrieval_attempts": 1}) == {"table_error": None}
    result = await graph.table_reasoning({**state, "retrieval_attempts": 2})
    assert (result.get("sources") == [{"text": "rows"}]) is queried
    assert enrich.await_count == int(queried)


async def test_the_query_loop_counts_every_tool_call_against_its_budget(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    offered = {"a1": ({"_id": ObjectId(), "filename": "Absence.xlsx"}, card(0, table))}
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([table]), "t0")})
    query = {"name": "RunSql", "args": {"sql": "SELECT count(*) FROM a1"}}
    turns = []

    async def reply(messages: list) -> AIMessage:
        turns.append(len(messages))
        return AIMessage("", tool_calls=[{**query, "id": f"q{len(turns)}-{n}"} for n in range(5)])

    monkeypatch.setattr(
        agent,
        "chat_model",
        lambda _: SimpleNamespace(bind_tools=lambda *a, **k: SimpleNamespace(ainvoke=reply)),
    )
    try:
        sources, all_failed = await agent._loop("How many?", offered, workspace, {})
    finally:
        workspace.close()
    # Five calls a turn: the second turn runs three, and the budget of eight ends the loop.
    assert len(turns) == 2 and len(sources) == agent.MAX_CALLS and not all_failed


def test_a_queried_worksheet_adds_its_context_to_search_and_not_its_rows(sheets: dict) -> None:
    queried = ("Table 9", "Table 3.1")
    contexts = {(name, ""): context(layout(sheets[name])) for name in queried}
    chosen = [sheets[name] for name in ("Table 9", "Table 3.1", "Index")]
    passages = spreadsheets.chunks(chosen, contexts)
    by_sheet = {p["worksheet"]: p["text"] for p in passages if p["worksheet"] in queried}
    # Titles, headers and footnotes are searchable, while the authorities' rows are not.
    assert "2017/18" in by_sheet["Table 9"] and "Darlington" not in by_sheet["Table 9"]
    assert "Number of enrolments in 2017/18" in by_sheet["Table 3.1"]
    assert "Note: 0" not in by_sheet["Table 3.1"]
    assert any(p["worksheet"] == "Index" for p in passages)


def test_a_table_of_running_text_is_searched_as_well_as_queried() -> None:
    rules = grid(
        [
            ["Expense", "Rule", "Limit"],
            ["Taxi", "Allowed after 21:00 or when carrying equipment for an event", 150],
            ["Hotel", "Book through the travel desk, at most one night before the event", 900],
        ]
    )
    names = grid([["Area", "Pupils"], ["Leeds", 5], ["York", 3]])
    assert reads_as_text(layout(rules)) and not reads_as_text(layout(names))


async def test_a_question_naming_a_row_offers_its_table_first(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table9, table1 = card(0, regions(sheets)), card(1, regions(sheets))
    table1 |= {"worksheet": "Table 1.1", "title": "Absence by school type", "values": []}
    document = {"_id": ObjectId(), "filename": "Absence.xlsx"}
    found = [
        {**document, "tables": [{**table1, "embedding": [1.0]}, {**table9, "embedding": [0.1]}]}
    ]
    monkeypatch.setattr(agent, "embed_query", AsyncMock(return_value=[1.0]))
    chosen = await agent.candidates("What are Darlington's persistent absentees?", found)
    assert [c["worksheet"] for _, c in chosen] == ["Table 9", "Table 1.1"]
    assert "darlington" in table9["values"] and "north east" in table9["values"]
    assert not agent.mentions("What about Darlingtonshire?", table9["values"])


def test_a_new_version_reports_its_table_changes_value_by_value() -> None:
    old = grid([["Area", "Pupils"], ["Leeds", 5], ["York", 3], ["Hull", 4]], "Counts")
    new = grid([["Area", "Pupils"], ["Leeds", 5], ["York", 7], ["Bath", 2]], "Counts")
    staff = grid([["Title"], ["Staff"], ["Area", "Staff"], ["Leeds", 9], ["York", 8]], "Staff")
    found = compare.changes([old], [new, staff])
    summary = {(c["kind"], c["summary"], c["before"], c["after"]) for c in found}
    assert summary == {
        ("changed", "Counts · York · Pupils", "3", "7"),
        ("added", "Counts · Bath", None, "Pupils: 2"),
        ("removed", "Counts · Hull", "Pupils: 4", None),
        ("added", "Staff", None, "Title Staff"),
    }
    assert compare.changes([new, staff], [new]) == [
        {"kind": "removed", "summary": "Staff", "before": "Title Staff", "after": None, "page": 1}
    ]


def test_the_same_workbook_twice_has_no_table_changes(sheets: dict) -> None:
    assert compare.changes(list(sheets.values()), list(sheets.values())) == []


def test_stray_numbers_below_a_table_are_neither_data_nor_a_value_column(sheets: dict) -> None:
    table = layout(sheets["Table 3.1"])
    assert "A" not in table.values and table.last_row == 22
    assert not reads_as_text(table)
    assert any("Number of enrolments in 2017/18" in note for note in table.notes)


def test_a_wider_block_below_leaves_a_narrow_tables_rows_as_data() -> None:
    rows = [["Name", "Pupils"], *([f"School {n}", n] for n in range(1, 21))]
    rows += [["Extra", 1, 2, 3, 4, 5], ["More", 6, 7, 8, 9, 10]]
    found = layout(grid(rows))
    assert found.first_row == 2 and len(found.rows) == 22


def test_a_total_row_filling_few_columns_ends_a_wide_table() -> None:
    rows = [["Area", *(f"Year {n}" for n in range(10))]]
    rows += [[f"Area {r}", *range(r, r + 10)] for r in range(5)]
    rows.append(["Grand total", 100])
    found = layout(grid(rows))
    assert found.last_row == 7 and 7 in found.rows and found.notes == []


def test_one_long_label_does_not_make_a_number_table_read_as_text() -> None:
    rows = [["Name", "Code", "Pupils"], [None, "A1", 4], [None, "A2", 5], [None, "A3", 6]]
    rows[2][0] = "A label long enough to pass the running-text length on its own"
    assert not reads_as_text(layout(grid(rows)))


def test_unusual_numbers_and_wide_sheets_neither_crash_nor_stall() -> None:
    long = "9" * 400
    sheet = spreadsheets.read(f"Name,Value\nB, 12 \nC,3\nA,{long}\n".encode(), "csv")[0]
    values = {cell.coordinate: cell.value for row in sheet.rows for cell in row}
    assert values["B2"] == 12 and values["B4"] == long
    assert layout(sheet).values == {"B": "Value"}
    assert not is_number(spreadsheets.Cell("A1", Decimal("sNaN"), "sNaN"))
    wide = grid([["Name", "Value"], ["A", 1], ["B", 2]])
    wide.rows.append([spreadsheets.Cell(f"{get_column_letter(16384)}10000", "far", "far")])
    wide.merged = ["A1:XFD1048576"]
    started = time.monotonic()
    assert layout(wide).last_row == 3
    assert time.monotonic() - started < 2


def test_promoted_header_rows_keep_merged_years_and_the_heading_above() -> None:
    sheet = grid(
        [
            ["Region", None, None, None, None],
            [None, 2020, None, 2021, None],
            [None, "Q1", "Q2", "Q1", "Q2"],
            ["North", 1, 2, 3, 4],
            ["South", 5, 6, 7, 8],
        ]
    )
    sheet.merged = ["B2:C2", "D2:E2"]
    found = layout(sheet)
    raised = promoted(found, [2, 3])
    assert raised.values == {"B": "2020 / Q1", "C": "2020 / Q2", "D": "2021 / Q1", "E": "2021 / Q2"}
    assert raised.labels["A"] == "Region" and sorted(raised.rows) == [4, 5]


def test_an_outer_heading_column_labels_the_rows_but_not_the_total() -> None:
    found = layout(
        grid(
            [
                ["Area", "Name", "Pupils"],
                ["NORTH", None, None],
                [None, "Leeds", 5],
                [None, "York", 3],
                ["SOUTH", None, None],
                [None, "Bath", 4],
                ["Grand total", None, 12],
            ]
        )
    )
    assert sorted(found.labels) == ["A", "B"]
    table = Table(found, "", "", derived(found), set(), {7}, set())
    names = {c.letter: c.name for c in table.columns}
    by_row = {r["_row"]: r for r in records(table)}
    assert by_row[4][names["A"]] == "NORTH" and by_row[6][names["A"]] == "SOUTH"
    assert by_row[7][names["A"]] == "Grand total" and by_row[7][names["B"]] is None


@pytest.mark.parametrize("upper", [True, False])
def test_year_headers_tell_value_columns_apart_in_a_version_diff(upper: bool) -> None:
    rows = [["Region", 2019, 2020], ["North", 100, 200], ["South", 300, 400]]
    if upper:
        rows.insert(0, [None, "Revenue", "Revenue"])
    edited = [list(row) for row in rows]
    edited[-2][1], edited[-1][1] = 999, 888
    found = {
        (c["summary"], c["before"], c["after"])
        for c in compare.changes([grid(rows)], [grid(edited)])
    }
    header = "Revenue / 2019" if upper else "2019"
    assert found == {
        (f"Sheet · North · {header}", "100", "999"),
        (f"Sheet · South · {header}", "300", "888"),
    }


def test_a_version_diff_pairs_repeated_labels_and_ignores_blank_cells() -> None:
    old = grid([["Area", "Pupils"], ["North", 1], ["North", 2], ["North", 3], ["South", 4]])
    new = grid([["Area", "Pupils"], ["North", 1], ["North", 3], ["South", 4]])
    assert [(c["kind"], c["summary"]) for c in compare.changes([old], [new])] == [
        ("removed", "Sheet · North (row 3)")
    ]
    wider = grid([["Area", "Pupils", "Staff"], ["North", 1, None], ["South", 4, 2], ["East", 5, 3]])
    narrow = grid([["Area", "Pupils"], ["North", 1], ["South", 4], ["East", 5]])
    # A new column's blank cell is no change, while its filled cells are.
    assert [c["summary"] for c in compare.changes([narrow], [wider])] == [
        "Sheet · South · Staff",
        "Sheet · East · Staff",
    ]


def test_a_version_diff_shares_its_list_fairly_and_in_document_order() -> None:
    first = [["Area", "Pupils"], *([f"A{n}", n] for n in range(150))]
    busy = grid(first, "Busy")
    edited = grid([first[0], *([name, value + 1] for name, value in first[1:])], "Busy")
    quiet = grid([["Area", "Pupils"], ["Leeds", 5], ["York", 3]], "Quiet")
    changed = grid([["Area", "Pupils"], ["Leeds", 6], ["York", 3]], "Quiet")
    found = compare.changes([busy, quiet], [edited, changed])
    summaries = [c["summary"] for c in found]
    assert summaries[:2] == ["Busy · A0 · Pupils", "Busy · A1 · Pupils"]
    assert summaries[compare.MAX_SHEET_CHANGES] == "Busy · 130 more changes"
    assert summaries[-1] == "Quiet · Leeds · Pupils"


def test_a_worksheet_turning_to_text_is_neither_added_nor_removed() -> None:
    numbers = grid([["Rule", "Limit"], ["Taxi", 150], ["Hotel", 900]], "Rules")
    words = grid(
        [
            ["Rule", "Limit"],
            ["Taxi, allowed after nine in the evening or when carrying equipment", 150],
            ["Hotel, booked through the travel desk at most one night before", 900],
        ],
        "Rules",
    )
    assert compare.changes([numbers], [words]) == []


async def test_table_changes_need_both_originals() -> None:
    previous = {"_id": ObjectId(), "source_format": "xlsx", "original_available": False}
    document = {"_id": ObjectId(), "source_format": "xlsx", "original_available": True}
    assert await compare.table_changes(previous, document) == []


def test_label_values_skip_summaries_keep_sheet_order_and_match_at_any_length() -> None:
    long = "State funded primary secondary and special schools"
    rows = [["Area", "Pupils"], ["Zeta (2019)", 1], [long, 2], ["Total", 3], ["Alpha", 4]]
    found = layout(grid(rows))
    values = card(0, Table(found, "", "", derived(found), set(), set(), set()))["values"]
    assert values == ["zeta 2019", long.lower(), "alpha"]
    assert agent.mentions(f"What about {long.lower()} in 2019?", values)
    assert not agent.mentions("What is the total?", values)


def test_a_documents_cards_share_one_budget_of_label_values() -> None:
    assert store.value_limit(1) == store.LABEL_VALUES
    assert store.value_limit(166) * 166 <= store.DOCUMENT_VALUES
    rows = [["Area", "Pupils"], *([f"Area {n}", n] for n in range(50))]
    found = layout(grid(rows))
    table = Table(found, "", "", derived(found), set(), set(), set())
    assert len(card(0, table, store.value_limit(2000))["values"]) == 10


def test_a_large_table_is_stored_in_seconds() -> None:
    rows = [["Area", "Pupils", "Staff"], *([f"Area {n}", n, n * 2] for n in range(20_000))]
    found = layout(grid(rows))
    table = Table(found, "", "", derived(found), set(), set(), set())
    started = time.monotonic()
    data = database([table])
    assert time.monotonic() - started < 10
    workspace = sandbox.Workspace({"a1": sandbox.Source(data, "t0")})
    try:
        assert workspace.run("SELECT count(*) FROM a1")["rows"] == [[20_000]]
    finally:
        workspace.close()


def test_a_column_without_a_header_is_named_by_its_letter() -> None:
    found = layout(grid([["North", 1, 2], ["South", 3, 4]]))
    assert [c.name for c in derived(found)] == ["column_a", "column_b", "column_c"]
    assert structure.slug("2019 (1)") == "c_2019"


def test_a_second_table_below_stays_searchable_as_notes() -> None:
    rows = [["Area", *(f"Year {n}" for n in range(10))]]
    rows += [[f"Area {r}", *range(r, r + 10)] for r in range(5)]
    rows += [[], ["Summary", "Pupils", "Staff"], ["Leeds", 5, 6], ["York", 7, 8]]
    found = layout(grid(rows))
    assert found.last_row == 6 and "Leeds | 5 | 6" in context(found)


def test_an_edited_data_row_reaches_only_the_table_diff() -> None:
    old = grid([["Area", "Pupils"], ["Leeds", 5], ["York", 3], ["Hull", 4]], "Counts")
    new = grid([["Area", "Pupils"], ["Leeds", 5], ["York", 7], ["Hull", 4]], "Counts")
    passages = [
        spreadsheets.chunks([sheet], {("Counts", ""): context(layout(sheet))})[0]["text"]
        for sheet in (old, new)
    ]
    assert passages[0] == passages[1]
    assert [c["summary"] for c in compare.changes([old], [new])] == ["Counts · York · Pupils"]


def test_a_table_search_passage_stays_within_its_size_however_long_its_notes() -> None:
    rows = [["Area", "Pupils"], ["Leeds", 5], ["York", 7], []]
    rows += [[f"Note {n}: " + "a long explanation " * 10] for n in range(400)]
    text = context(layout(grid(rows)))
    assert len(text) <= CONTEXT_CHARS and text.endswith("explanation ".strip())


def test_closing_while_a_query_is_prepared_stops_it_at_once(sheets: dict) -> None:
    workspace = sandbox.Workspace({"a1": sandbox.Source(database([regions(sheets)]), "t0")})
    planned, resume = threading.Event(), threading.Event()
    read = workspace.tables

    def paused(sql: str) -> set[str]:
        planned.set()
        resume.wait(5)
        return read(sql)

    workspace.tables = paused
    errors: list[str] = []

    def query() -> None:
        try:
            workspace.run("SELECT count(*) FROM range(2000000000) x, range(1000) y")
        except sandbox.QueryError as error:
            errors.append(str(error))

    runner = threading.Thread(target=query)
    runner.start()
    assert planned.wait(5)
    started = time.perf_counter()
    closer = threading.Thread(target=workspace.close)
    closer.start()
    time.sleep(0.1)
    resume.set()
    closer.join(5)
    runner.join(5)
    assert time.perf_counter() - started < 2
    assert errors == ["The tables are closed."]
    with pytest.raises(sandbox.QueryError, match="closed"):
        workspace.run("SELECT 1")


def test_a_merged_heading_starting_left_of_the_values_heads_them(sheets: dict) -> None:
    found = layout(sheets["Table 5.4"])
    assert found.header_rows[0] == 7
    assert "Persistent absentees (2)" in found.values["E"]


def test_a_signalling_decimal_reads_as_non_finite() -> None:
    assert spreadsheets.display(Decimal("sNaN"), "0.00") == "sNaN [non-finite]"


def test_a_merged_range_is_recorded_once_and_a_range_outside_the_sheet_is_refused() -> None:
    meta: dict = {"merged": []}
    spreadsheets._merged("A1:B2", meta)
    spreadsheets._merged("A1:B2", meta)
    assert meta["merged"] == ["A1:B2"]
    for ref in ["A1:XFE2", "B2:A1", "not a range"]:
        with pytest.raises(ApiError):
            spreadsheets._merged(ref, meta)


def test_a_title_far_above_a_headerless_table_is_not_its_header() -> None:
    rows: list[list[object]] = [[None, "Annual report"]] + [[None] * 3] * 28
    rows += [[f"Region {n}", n, n + 1] for n in range(6)]
    found = layout(grid(rows))
    assert found.header_rows == [] and "Annual report" in found.title


def test_a_sparse_first_data_row_stays_data() -> None:
    rows = [["Name", "Q1", "Q2", "Q3", "Q4", "Q5"], ["North", 5, None, None, None, None]]
    rows += [[f"Area {n}", n, n, n, n, n] for n in range(5)]
    found = layout(grid(rows))
    assert found.header_rows == [1] and found.rows[2]["B"].value == 5


def test_a_heading_between_promoted_header_rows_joins_the_label_header() -> None:
    rows: list[list[object]] = [["Region", "Count", "Rate"], [None, 2020, 2021], ["North"]]
    rows += [[None, 2022, 2023]] + [[f"Area {n}", n, n + 0.5] for n in range(5)]
    found = layout(grid(rows))
    lifted = promoted(found, [2, 4])
    assert "North" in lifted.labels["A"] and 3 not in lifted.headings


def test_a_merged_label_name_just_above_a_headerless_table_names_its_column() -> None:
    sheet = grid([["Region"], [None]] + [[f"Area {n}", n, n + 1] for n in range(5)])
    sheet.merged = ["A1:A2"]
    assert layout(sheet).labels["A"] == "Region"


def test_running_text_must_fill_half_the_rows_to_read_as_text() -> None:
    long = "x" * 60
    rows = [["Note", "Value"]] + [[long if n < 2 else None, n] for n in range(5)]
    assert reads_as_text(layout(grid(rows))) is False


def test_a_value_whose_format_is_not_understood_has_no_displayed_text() -> None:
    sheet = grid([["Item", "Cost"]] + [[f"Item {n}", n * 1000] for n in range(4)])
    sheet.rows[1][1].text, sheet.rows[1][1].rendered = "0 [format: 0.00E+00]", False
    found = layout(sheet)
    rows = records(Table(found, "Costs", "", derived(found), set(), set(), set()))
    assert rows[0]["cost"] == 0 and rows[0]["cost_shown"] is None
    assert rows[1]["cost_shown"] == "1000"


def test_hidden_rows_and_hidden_columns_stay_apart() -> None:
    book = Workbook()
    sheet = book.active
    sheet.append(["Region", "Sales", "Check"])
    for n in range(5):
        sheet.append([f"Region {n}", n * 10, n])
    sheet.row_dimensions[3].hidden = True
    sheet.column_dimensions["C"].hidden = True
    buffer = io.BytesIO()
    book.save(buffer)
    found = layout(spreadsheets.read(buffer.getvalue(), "xlsx")[0])
    table = Table(found, "Sales", "", derived(found), set(), set(), set())
    hidden = {row["_row"]: row["row_hidden"] for row in records(table)}
    assert hidden[3] is True and hidden[2] is False
    assert {c["letter"]: c["hidden"] for c in card(0, table)["columns"]} == {
        "A": False,
        "B": False,
        "C": True,
    }


ITEMS = ["Laptop", "Phone", "Tablet", "Monitor", "Mouse"]
CITIES = ["Jakarta", "Bandung", "Surabaya", "Medan", "Bali"]


def two_tables(named: bool) -> list[spreadsheets.Sheet]:
    book = Workbook()
    sheet = book.active
    sheet.title = "Report"
    if named:
        sheet.append(["Item", "Sales", None, "City", "Budget"])
        for n, (item, city) in enumerate(zip(ITEMS, CITIES, strict=True)):
            sheet.append([item, 100 + n, None, city, 900 - n])
        sheet.add_table(ExcelTable(displayName="Sales", ref="A1:B6"))
        sheet.add_table(ExcelTable(displayName="Budget", ref="D1:E6"))
    else:
        sheet.append(["Sales report"])
        sheet.append([])
        sheet.append(["Item", "Sales"])
        for n, item in enumerate(ITEMS):
            sheet.append([item, 100 + n])
        sheet.append([])
        sheet.append(["City", "Budget"])
        for n, city in enumerate(CITIES):
            sheet.append([city, 900 - n])
    buffer = io.BytesIO()
    book.save(buffer)
    return spreadsheets.read(buffer.getvalue(), "xlsx")


def region_rows(sheet: spreadsheets.Sheet) -> dict[str, list[dict]]:
    found = {}
    for part in table_regions(sheet):
        laid = layout(part)
        found[part.region] = records(Table(laid, "", "", derived(laid), set(), set(), set()))
    return found


@pytest.mark.parametrize("named", [False, True])
def test_two_tables_on_one_sheet_keep_their_own_rows_and_headers(named: bool) -> None:
    [sheet] = two_tables(named)
    found = region_rows(sheet)
    first, second = ("Sales", "Budget") if named else ("table 1", "table 2")
    assert [row["item"] for row in found[first]] == ITEMS
    assert [row["sales"] for row in found[first]] == [100, 101, 102, 103, 104]
    assert {row["city"]: row["budget"] for row in found[second]}["Jakarta"] == 900
    if not named:
        assert layout(table_regions(sheet)[0]).title == ["Sales report"]


@pytest.mark.parametrize("lead", [["Table 2: Forecast"], [None, "FY 2026"]])
def test_a_table_stacked_under_a_title_or_upper_header_is_its_own_region(lead: list) -> None:
    first = [["Region", "Q1", "Q2", "Q3"], ["North", 1, 2, 3], ["South", 3, 4, 5], [None]]
    sheet = grid([*first, lead, ["Region", "Q4", "Q5", "Q6"], ["East", 5, 6, 7], ["West", 7, 8, 9]])
    sheet.merged = ["B5:D5"] if lead[0] is None else []
    assert [part.cell_range for part in table_regions(sheet)] == ["A1:D3", "A5:D8"]


def test_a_title_above_one_table_stays_with_it(sheets: dict) -> None:
    assert table_regions(sheets["Table 1.1"]) == [sheets["Table 1.1"]]
    [sheet] = two_tables(named=False)
    rows = [row for row in sheet.rows if position(row[0])[0] < 9]
    alone = spreadsheets.Sheet("Report", 1, rows)
    assert table_regions(alone) == [alone]


def test_each_region_has_its_own_passage_range_and_table_change() -> None:
    [old] = two_tables(named=False)
    parts = table_regions(old)
    contexts = {("Report", part.region): context(layout(part)) for part in parts}
    passages = spreadsheets.chunks(parts, contexts)
    assert [p["cell_range"] for p in passages] == ["A1:B8", "A10:B15"]
    [new] = two_tables(named=False)
    budget = next(cell for row in new.rows for cell in row if cell.coordinate == "B11")
    budget.value, budget.text = 950, "950"
    changes = compare.changes([old], [new])
    assert [item["summary"] for item in changes] == ["Report · table 2 · Jakarta · Budget"]


def test_a_region_turning_to_text_or_an_unrendered_value_still_compares() -> None:
    first = [["Region", "Q1"], ["North", 1], ["South", 2], [None]]
    old = grid([*first, ["Region", "Q2"], ["East", 5], ["West", 6]], "S1")
    prose = "a long note that reads as text " * 2
    new = grid([*first, ["Region", "Q2"], ["East", prose], ["West", prose]], "S1")
    assert compare.changes([old], [new]) == []
    edited = grid([*first, ["Region", "Q2"], ["East", 5], ["West", 7]], "S1")
    for sheet in (old, edited):
        for cell in [c for row in sheet.rows for c in row if c.coordinate == "B7"]:
            cell.rendered = False
    [item] = compare.changes([old], [edited])
    assert (item["summary"], item["before"], item["after"]) == (
        "S1 · table 2 · West · Q2",
        "6.0",
        "7.0",
    )


def test_cards_are_trimmed_to_fit_the_document_or_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from knowledge_assistant.tables import index

    rows = [["Area", "Pupils"]] + [[f"Area number {n}", n] for n in range(400)]
    found = layout(grid(rows))
    table = Table(found, "Areas", "", derived(found), set(), set(), set())
    vectors = [[0.5] * 768]
    whole = bson.encode({"tables": index._fitted([table], vectors)})
    assert "cut" not in index._fitted([table], vectors)[0]
    monkeypatch.setattr(index, "MAX_CARDS_BYTES", len(whole) - 2000)
    [trimmed] = index._fitted([table], vectors)
    assert trimmed["cut"] and len(trimmed["values"]) < 400 and trimmed["samples"]
    monkeypatch.setattr(index, "MAX_CARDS_BYTES", 1000)
    with pytest.raises(ApiError, match="more or wider tables"):
        index._fitted([table], vectors)
