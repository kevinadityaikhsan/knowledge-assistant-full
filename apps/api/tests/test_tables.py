"""Spreadsheet tables from layout to the query loop, on the public absence workbook."""

import asyncio
import contextlib
import dataclasses
import io
import json
import os
import tempfile
import threading
import time
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import bson
import duckdb
import httpx
import pytest
import table_specs
from bson import ObjectId
from held import held
from openpyxl import Workbook
from openpyxl.utils.cell import coordinate_from_string, get_column_letter
from openpyxl.worksheet.table import Table as ExcelTable
from table_specs import laid, named, plain_table, table

from knowledge_assistant.chat import grounding
from knowledge_assistant.clients import mock_llm
from knowledge_assistant.decisions import Judgment
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.documents.spreadsheets import is_number
from knowledge_assistant.indexing import chunking, statements
from knowledge_assistant.indexing.chunking import CHUNK_SIZE, chunk_sheets
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.html import seen
from knowledge_assistant.tables import (
    compare,
    discovery,
    display,
    index,
    observations,
    queries,
    query_labels,
    sandbox,
    store,
    structure,
)
from knowledge_assistant.tables.layout import heading, lead, text_rows
from knowledge_assistant.tables.store import card, workbook
from knowledge_assistant.tables.structure import Column, Table, records
from knowledge_assistant.visualizations import datasets

WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)


# Each workbook table's range, header rows and label columns, as a specification gives them.
SPECIFIED = {
    "Table 1.1": ("B7:I52", (7, 8), "BCD"),
    "Table 3.1": ("B7:V22", (7, 8, 9), "B"),
    "Table 5.4": ("B7:AE44", (7, 8, 9), "BC"),
    "Table 9": ("B7:AE184", (7, 8, 9), "BCD"),
}


# The footnote marks that end a label column's texts, as a specification reads them from the notes.
MARKED = {"Table 9": [("D", "(5)")]}


def specified(sheets: dict, name: str) -> Table:
    """A workbook table with header-derived names, its marks and no row roles."""
    cell_range, header_rows, labels = SPECIFIED[name]
    found = plain_table(sheets[name], labels, header_rows, cell_range)
    marks = [
        structure.Mark(letter=letter, mark=mark, note="") for letter, mark in MARKED.get(name, [])
    ]
    found.marks, faults = structure._marked(table(cell_range, [], marks=marks), found.layout)
    assert not faults, faults
    return found


def searched(sheets: dict, name: str) -> index.SearchInputs:
    return index.search_inputs(0, specified(sheets, name))


def inputs(sheet: spreadsheets.Sheet, labels: str = "A") -> index.SearchInputs:
    return index.search_inputs(0, plain_table(sheet, labels))


def as_text(table: Table, letter: str) -> Table:
    """The table with one label column read as running text."""
    table.columns = [
        dataclasses.replace(c, type="text") if c.letter == letter else c for c in table.columns
    ]
    return table


@pytest.fixture(scope="module")
def sheets() -> dict[str, spreadsheets.Sheet]:
    return {s.name: s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")}


def regions(sheets: dict) -> Table:
    """Table 9 as a specification describes it, with region rows heading their authorities."""
    found = specified(sheets, "Table 9")
    groups = {row for row, cells in found.layout.rows.items() if "B" not in cells and row > 11}
    return Table(found.layout, "Table 9", "", found.columns, dict.fromkeys(groups, 1), {11}, groups)


def test_a_specified_table_reads_headers_labels_headings_and_notes(sheets: dict) -> None:
    table9 = specified(sheets, "Table 9").layout
    assert table9.header_rows == [7, 8, 9] and len(table9.rows) == 164
    assert table9.values["F"] == (
        "State-funded primary schools / Percentage of sessions missed (2): / Overall absence"
    )
    assert {"B", "D"} <= set(table9.labels)
    assert any("2017/18" in note for note in table9.notes)
    table1 = specified(sheets, "Table 1.1").layout
    assert table1.headings[10] == {"B": "State-funded primary, secondary and special schools"}
    assert table1.values["I"] == "Six half terms / 2018/19"


def test_rows_carry_their_headings_and_keep_displayed_values(sheets: dict) -> None:
    table = specified(sheets, "Table 1.1")
    names = {c.letter: c.name for c in table.columns}
    row = next(r for r in records(table) if r["_row"] == 50)
    assert row[names["B"]] == "Special schools"
    assert row[names["D"]] == "Overall absence"
    assert row[names["E"]] == pytest.approx(9.4, abs=0.05) and row[names["E"] + "_shown"] == "9.4"


def test_sql_answers_grouped_and_ranked_questions_from_the_stored_table(sheets: dict) -> None:
    table = regions(sheets)
    names = {c.letter: c.name for c in table.columns}
    workspace = sandbox.Workspace({"a1": sandbox.Source(workbook([table]), "t0")})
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
        assert (counted["sorted_by"], top["sorted_by"]) == ("n", pct)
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
    workspace = sandbox.Workspace({"a1": sandbox.Source(workbook([regions(sheets)]), "t0")})
    try:
        with pytest.raises(sandbox.QueryError):
            workspace.run(sql)
    finally:
        workspace.close()


async def test_closing_during_a_query_stops_it_and_keeps_the_cancellation(sheets: dict) -> None:
    workspace = sandbox.Workspace({"a1": sandbox.Source(workbook([regions(sheets)]), "t0")})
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


async def test_cancelling_a_table_session_mid_query_propagates_and_closes_duckdb(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    offered = {"a1": ({"_id": ObjectId(), "filename": "Absence.xlsx"}, card(0, table))}
    workspace = sandbox.Workspace({"a1": sandbox.Source(workbook([table]), "t0")})
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=b""))
    monkeypatch.setattr(queries, "Workspace", lambda sources: workspace)
    session = queries.TableSession(offered)
    task = asyncio.create_task(
        session.run_sql({"sql": "SELECT count(*) FROM range(100000000000)"}, {}, 1)
    )
    await asyncio.sleep(0.3)
    task.cancel()
    try:
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        await session.close()
    with pytest.raises(duckdb.ConnectionException):
        workspace.connection.execute("SELECT 1")


def test_a_query_that_runs_too_long_is_stopped(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "SECONDS", 0.2)
    workspace = sandbox.Workspace({"a1": sandbox.Source(workbook([regions(sheets)]), "t0")})
    try:
        with pytest.raises(sandbox.QueryError, match="longer than"):
            workspace.run("SELECT count(*) FROM range(100000000000)")
    finally:
        workspace.close()


async def test_table_session_describes_and_runs_sql_into_cited_sources(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    found = card(0, table)
    document = {"_id": ObjectId(), "filename": "Absence.xlsx"}
    pct = {c.letter: c.name for c in table.columns}["AE"]
    found["row_labels"] = store.row_labels(table)
    place = {"document_id": str(document["_id"]), "chunk_id": "c", "words": []}
    place |= {key: found[key] for key in ("table", "worksheet", "title")}
    monkeypatch.setattr(discovery, "located", AsyncMock(return_value=[place]))
    read = AsyncMock(return_value={(str(document["_id"]), "t0"): (document, found)})
    monkeypatch.setattr(discovery, "cards", read)
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Highest rate?")}
    briefs, offered = await discovery.discover(state)
    assert len(briefs) == 1 and offered == {"a1": (document, found)}
    read.assert_awaited_once_with([place], ["school"])
    session = queries.TableSession(offered)
    results: dict = {}
    try:
        described, failed = session.describe({"alias": "a1"})
        assert not failed and "row_labels" not in described and "LA Code" in described
        added: list[dict] = []
        bad_reply = await session.run_sql({"sql": "SELECT nope"}, results, added)
        assert bad_reply.startswith("Error:") and added == []
        reply = await session.run_sql(
            {"sql": f"SELECT max(\"{pct}\") AS top FROM a1 WHERE row_kind = 'data'"}, results, added
        )
        assert '"mode": "computed"' in reply and '"sources": {"a1": 1}' in reply
        top = {"sql": f'SELECT "{pct}" FROM a1 ORDER BY 1 DESC LIMIT 3'}
        listing = await session.run_sql(top, results, [])
        assert "LIMIT left rows out" in listing
        assert "LIMIT left rows out" not in reply
        # Values shown rounded are worked with in SQL, which a computed result already is.
        assert queries.ROUNDED in listing and queries.ROUNDED not in reply
        # Rates between 10 and 12 differ by under 2, where three digits would show two decimals.
        near = f'FROM a1 WHERE "{pct}" BETWEEN 10 AND 12'
        spread = f'SELECT max("{pct}") - min(CAST("{pct}" AS DOUBLE)) AS spread {near}'
        ratio = f'SELECT max("{pct}") / min("{pct}") AS ratio {near}'
        ((shown,),) = json.loads(await session.run_sql({"sql": spread}, results, []))["rows"]
        ((times,),) = json.loads(await session.run_sql({"sql": ratio}, results, []))["rows"]
        assert len(shown.partition(".")[2]) == 1 and len(times.partition(".")[2]) != 1
        assert not grounding.unsupported(shown, grounding.allowed("", results))
        # The model reads the value as the sheet shows it.
        assert json.loads(reply)["rows"] == [["16.1"]]
        assert [s.get("worksheet") for s in added] == ["Table 9"]
        assert added[0]["cell_range"] == table.layout.source_range == "A7:AE193"
        assert "16.1" in added[0]["text"]
        # A calculation over more rows than a reference names leaves its cells out.
        assert added[0]["cells"] == []
        label = next(c for c in table.columns if c.type in queries.LABEL_TYPES)
        listed: list[dict] = []
        top_row = f'SELECT _row, "{label.name}", "{pct}" FROM a1 ORDER BY "{pct}" DESC LIMIT 1'
        await session.run_sql({"sql": top_row}, results, listed)
        (row,) = {coordinate_from_string(cell)[1] for cell in listed[0]["cells"]}
        assert row in table.layout.rows
        assert listed[0]["cells"] == [f"{label.letter}{row}", f"AE{row}"]
        # A selection without `_row` still marks the sheet rows it read, in its own order.
        plain = f'SELECT "{label.name}", "{pct}" FROM a1 ORDER BY "{pct}" DESC LIMIT 2'
        unrowed: list[dict] = []
        await session.run_sql({"sql": plain}, results, unrowed)
        assert unrowed[0]["cells"][:2] == listed[0]["cells"] and len(unrowed[0]["cells"]) == 4
        # A calculation over few rows marks the column it read in each of them.
        both = sorted({coordinate_from_string(cell)[1] for cell in unrowed[0]["cells"]})
        few = f'SELECT max("{pct}") FROM a1 WHERE _row IN ({", ".join(map(str, both))})'
        counted: list[dict] = []
        await session.run_sql({"sql": few}, results, counted)
        assert counted[0]["cells"] == [f"AE{number}" for number in both]
        none = f'SELECT _row, "{pct}" FROM a1 WHERE "{label.name}" = \'no such row\''
        nothing: list[dict] = []
        await session.run_sql({"sql": none}, results, nothing)
        assert nothing[0]["cells"] is None
    finally:
        await session.close()


async def test_a_filter_no_label_matches_is_told_with_the_labels_to_choose_from() -> None:
    labels = [*(f"Council {n}" for n in range(150)), "2024/25r", "2025/26p", "Construction"]
    rows = [
        {"_row": n, "row_group": "Construction work", "label": label, "deaths": n}
        for n, label in enumerate(labels, 1)
    ]
    texts = {"header": "", "unit": "", "period": "", "label": ""}
    columns = [
        {**texts, "name": "label", "type": "category"},
        {**texts, "name": "deaths", "type": "count"},
    ]
    table = {"passage": 1, "columns": columns, "records": rows}
    session = queries.TableSession({"p1": ({"_id": "d", "filename": "a.pdf"}, table)})

    async def note(where: str) -> str:
        found = {"tables": ["p1"], "sql": f"SELECT deaths FROM p1 WHERE {where}"}
        return await session.unlabelled(found)

    try:
        assert await note("label = '2024/25' OR label = 'urin'") == (
            "No row is labelled '2024/25', 'urin'. "
            "List the labels with SELECT DISTINCT to choose one."
        )
        for matched in (
            "label ILIKE '%2025/26%'",
            "label = 'Council 149' AND row_kind = 'data'",
            "label = 'Council 1' AND row_group = 'Construction work'",
        ):
            assert await note(matched) == ""
        assert query_labels.unlabelled("SELECT 1 WHERE label = 'curing'", ["Urine", "Blood"]) == (
            "No row is labelled 'curing'. The labels are 'Blood', 'Urine'."
        )
    finally:
        await session.close()


async def test_no_spreadsheet_in_scope_returns_empty_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(discovery, "located", AsyncMock(return_value=[]))
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Who approves?")}
    assert await discovery.discover(state) == ([], {})


async def test_a_follow_up_keeps_the_alias_of_a_table_it_carries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = ({"_id": ObjectId(), "filename": f"{n}.xlsx"} for n in "ab")
    held = {"table": "t0", "worksheet": "Counts", "title": "Counts", "rows": 1, "columns": []}
    stored = {(str(d["_id"]), "t0"): (d, held) for d in (first, second)}

    found = [{**held, "document_id": str(d["_id"]), "words": []} for d in (first, second)]
    monkeypatch.setattr(discovery, "located", AsyncMock(return_value=found))
    monkeypatch.setattr(discovery, "cards", AsyncMock(return_value=stored))
    monkeypatch.setattr(discovery, "candidates", AsyncMock(side_effect=lambda _, pairs: pairs))
    carried = [
        {"document_id": str(second["_id"]), "table": "t0", "alias": "a1"},
        {"document_id": str(ObjectId()), "table": "t0", "alias": "a2"},
        {"document_id": str(first["_id"]), "table": "p1", "alias": "p1"},
    ]
    state = {
        "space_ids": ["school"],
        "analysis": SimpleNamespace(question="Only the north"),
        "visualization_context": {"visualization": {"tables": carried}},
    }
    _, offered = await discovery.discover(state)
    # One out of scope since is not offered, and a passage's table is offered with its passage.
    assert {alias: d["filename"] for alias, (d, _) in offered.items()} == {
        "a1": "b.xlsx",
        "a2": "a.xlsx",
    }


async def test_an_unreadable_tables_file_becomes_a_tool_error(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    offered = {"a1": ({"_id": ObjectId(), "filename": "Absence.xlsx"}, card(0, table))}
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=b"not a database"))
    session = queries.TableSession(offered)
    try:
        sources: list[dict] = []
        reply = await session.run_sql({"sql": "SELECT count(*) FROM a1"}, {}, sources)
    finally:
        await session.close()
    assert sources == [] and reply.startswith("Error: The spreadsheet tables")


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
    found = laid(sheet)
    columns = [
        Column(c.letter, c.name, c.header, "category" if c.letter == "C" else c.type, c.label)
        for c in named(found)
    ]
    table = Table(found, "", "", columns, {}, set(), set())
    workspace = sandbox.Workspace({"a1": sandbox.Source(workbook([table]), "t0")})
    try:
        result = workspace.run("SELECT name, sales, year, profit FROM a1 ORDER BY _row")
    finally:
        workspace.close()
    assert result["rows"] == [["North", 100.5, "2024", 7.0], ["South", 80.0, "2023", 5.0]]


def test_csv_codes_stay_text_in_a_label_column() -> None:
    sheet = spreadsheets.read(b"Code,Region,Pupils\n007,North,1200\n008,South,950.5\n", "csv")[0]
    rows = records(plain_table(sheet, "AB"))
    assert [(r["code"], r["pupils"]) for r in rows] == [("007", 1200.0), ("008", 950.5)]


def test_excel_error_cells_are_not_numbers() -> None:
    error = spreadsheets.Cell("B2", 7, "[#DIV/0!]", error="#DIV/0!")
    nan = spreadsheets.Cell("B3", float("nan"), "nan")
    assert not is_number(error) and not is_number(nan)
    assert is_number(spreadsheets.Cell("B4", 7, "7"))


def test_a_large_sheet_is_laid_out_in_linear_time() -> None:
    sheet = grid([["Region", *range(2000, 2030)], *[[f"R{i}", *range(30)] for i in range(2000)]])
    started = time.perf_counter()
    found = laid(sheet)
    assert len(found.rows) == 2000
    assert time.perf_counter() - started < 5


def test_the_mock_model_leaves_every_cell_out_of_a_specification_the_schema_accepts() -> None:
    body = {"model": "specify", "response_format": {"json_schema": {}}}
    body["response_format"]["json_schema"]["schema"] = structure.SheetSpec.model_json_schema()
    reply = mock_llm.respond(httpx.Request("POST", "http://llm/chat/completions", json=body))
    text = reply.json()["choices"][0]["message"]["content"]
    spec = structure.SheetSpec.model_validate_json(text)
    found = grid([["Area", "Pupils"], ["Leeds", 5]])
    assert spec.tables == [] and table_specs.read(found, left=spec.left_out) == []


def test_header_rows_written_as_numbers_become_headers() -> None:
    sheet = grid([["Region", 2019, 2020], ["North", 5, 6], ["South", 7, 8]])
    roles = [table_specs.role("A", "category", "Region")]
    years = (("B", "2019"), ("C", "2020"))
    roles += [table_specs.role(x, "count", "Sales", period=y) for x, y in years]
    [table] = table_specs.read(sheet, table_specs.table("A1:C3", roles))
    assert [c.header for c in table.columns] == ["Region", "2019", "2020"]
    assert [r["region_a"] for r in records(table)] == ["North", "South"]


def test_group_headings_name_their_rows_and_a_total_belongs_to_no_group() -> None:
    rows = [["Area", "Pupils"], ["NORTH", None], ["Leeds", 5], ["York", 3], ["Total", 8]]
    found = laid(grid(rows))
    table = Table(found, "", "", named(found), {2: 1}, {5}, set())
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
    assert discovery.names(question, name) is named


def test_citations_follow_the_tables_duckdb_finds_in_the_query(sheets: dict) -> None:
    data = workbook([regions(sheets), regions(sheets)])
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


async def test_table_session_validates_arguments_and_records_stored_and_computed_results(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = regions(sheets)
    names = {c.letter: c.name for c in table.columns}
    offered = {"a1": ({"_id": ObjectId(), "filename": "Absence.xlsx"}, card(0, table))}
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    session = queries.TableSession(offered)
    results: dict = {}
    try:
        bad_alias, alias_failed = session.describe({"alias": "a9"})
        assert alias_failed and "no table" in bad_alias
        sources: list[dict] = []
        bad_sql = await session.run_sql({"sql": 5}, results, sources)
        assert bad_sql.startswith("Error:")
        plain = f'SELECT "{names["D"]}" AS area, "{names["AE"]}", _row FROM a1'
        r1 = await session.run_sql(
            {"sql": f"{plain} WHERE row_kind = 'data' LIMIT 2"}, results, sources
        )
        r2 = await session.run_sql(
            {"sql": "SELECT row_group, count(*) AS n FROM a1 GROUP BY row_group"}, results, sources
        )
        unrowed = f"""SELECT "{names["D"]}" AS area, "{names["AE"]}" FROM a1
            WHERE row_kind = 'data' LIMIT 2"""
        await session.run_sql({"sql": unrowed}, results, sources)
        texts = f"""SELECT _row, "{names["D"]}" AS area, "{names["AE"]}_shown",
            "{names["AE"]}" * 2 AS twice FROM a1 WHERE row_kind = 'data' LIMIT 2"""
        await session.run_sql({"sql": texts}, results, sources)
    finally:
        await session.close()
    assert "projection" not in r1 and "projection" not in r2
    # Both queries read one worksheet, so they share its one source.
    assert len(sources) == 1 and "row_group, count(*)" in sources[0]["text"]
    stored_res, comp_res, unrowed_res, texts_res = results.values()
    # Displayed text without its value column, and a number worked out, are values to chart.
    assert [(c["role"], c["type"]) for c in texts_res["columns"][1:]] == [
        ("label", "category"),
        ("value", stored_res["columns"][1]["type"]),
        ("value", "measure"),
    ]
    assert texts_res["rows"][0][2] == float(stored_res["rows"][0][3])
    # A projection without `_row` is typed like one with it, each row's kind and text included.
    assert unrowed_res["mode"] == "stored" and unrowed_res["rows"][0][2] == stored_res["rows"][0][2]
    assert [c["role"] for c in unrowed_res["columns"]] == ["label", "value", "row", "shown"]
    assert stored_res["mode"] == "stored" and comp_res["mode"] == "computed"
    # Companion displayed-text column is auto-attached for projected value columns.
    assert [(c["name"], c["role"], c["letter"]) for c in stored_res["columns"]] == [
        ("area", "label", "D"),
        (names["AE"], "value", "AE"),
        ("_row", "row", None),
        (f"{names['AE']}_shown", "shown", "AE"),
    ]
    assert set(stored_res["row_meta"]) == {str(r[2]) for r in stored_res["rows"]}
    assert [(c["name"], c["role"], c["type"]) for c in comp_res["columns"]] == [
        ("row_group", "label", "category"),
        ("n", "value", "count"),
    ]


def test_a_queried_worksheet_adds_its_context_to_search_and_not_its_rows(sheets: dict) -> None:
    queried = ("Table 9", "Table 3.1")
    contexts = {(name, ""): searched(sheets, name) for name in queried}
    chosen = [sheets[name] for name in ("Table 9", "Table 3.1", "Index")]
    passages = chunk_sheets(chosen, contexts)
    by_sheet = {p["worksheet"]: p["text"] for p in passages if p["worksheet"] in queried}
    # Titles, headers and footnotes are searchable, while the authorities' rows are not.
    assert "2017/18" in by_sheet["Table 9"] and "Darlington" not in by_sheet["Table 9"]
    assert "Number of enrolments in 2017/18" in by_sheet["Table 3.1"]
    assert "Note: 0" not in by_sheet["Table 3.1"]
    assert any(p["worksheet"] == "Index" for p in passages)
    # The table passage cites the title, header and note cells it quotes, not the whole sheet.
    table9 = next(p for p in passages if p["worksheet"] == "Table 9" and p["kind"] == "table")
    rows = {int(cell.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")) for cell in table9["cells"]}
    assert {"A1", "B7", "C8", "AE9"} <= set(table9["cells"]) and {7, 8, 9} <= rows
    assert not rows & set(specified(sheets, "Table 9").layout.rows)
    # Its rows' labels are kept beside its text, so a question naming one finds the table.
    assert {"darlington", "north east"} <= set(table9["row_labels"]) and table9["table"] == "t0"
    assert not any("row_labels" in p for p in passages if p["kind"] != "table")
    assert all(p["cells"] is None for p in passages if p["kind"] != "table")


def place(document: str, title: str = "Counts") -> dict:
    """A table as the search returns it."""
    shown = {"table": "t0", "worksheet": "Sheet", "title": title}
    return {**shown, "document_id": document, "chunk_id": document}


def judged_first(question: str, found: list[dict], **holding: list[dict]) -> list[str]:
    """The documents judged, given which tables hold each word of the question in a row label."""
    held = {word: {table["chunk_id"] for table in tables} for word, tables in holding.items()}
    called = discovery.ordered(question, found, held)
    return [table["document_id"] for table in called[: discovery.JUDGED_TABLES]]


def test_a_table_with_many_passages_takes_one_turn_and_its_words_count_once() -> None:
    long, near = [place("long") | {"chunk_id": n} for n in ("1", "2", "3")], place("near")
    others = [place("other 1"), place("other 2")]
    found = [near, long[1], *others, long[0], long[2]]
    # One table holds "leeds" and two hold "pupils", so its rarer word leads.
    held = {"pupils": others, "leeds": long}
    assert judged_first("pupils in leeds", found, **held) == ["long", "other 1", "near", "other 2"]
    assert discovery.ordered("leeds", found, {"leeds": {"1", "2", "3"}})[0]["chunk_id"] == "2"


def test_a_rare_row_is_judged_however_many_tables_are_nearer_or_share_a_common_one() -> None:
    nearer = [place(f"near {n}") for n in range(500)]
    total, rare = [place(f"total {n}") for n in range(500)], place("rare")
    question = "How many in total were absent in Bristol?"
    found = [*nearer, *total, rare]
    judged = judged_first(question, found, total=[*total, rare], bristol=[rare])
    assert len(judged) == len(set(judged)) == discovery.JUDGED_TABLES
    # A table holding the rarest word comes first, as it stands for its document in the finder.
    assert judged[:3] == ["rare", "total 0", "near 0"]


def test_the_labels_asked_about_lead_those_holding_a_common_word() -> None:
    labels = ["england", "yorkshire and the humber", "bristol city of", "south west"]
    words = ["bristol", "the"]
    assert discovery.leading(labels, words) == [
        "bristol city of",
        "yorkshire and the humber",
        "england",
        "south west",
    ]
    assert discovery.leading(labels, []) == labels
    # A near spelling may name another place, so only the word as written leads.
    assert discovery.leading(labels, ["bristoll"]) == labels


def test_a_table_the_question_names_is_judged_and_a_shared_name_hides_no_rare_row() -> None:
    near = [place(f"near {n}") for n in range(100)]
    asked = "What does Table 5.3 show for Darlington?"
    assert judged_first(asked, [*near, place("far", title="Table 5.3")])[0] == "far"
    shared = [place(f"shared {n}", title="Table 5.3") for n in range(100)]
    rare = place("rare", title="Table 5.3")
    assert "rare" in judged_first(asked, [*near, *shared, rare], darlington=[rare])[:3]


async def test_a_table_counts_only_when_judged_to_hold_the_answer_named_or_not(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    labels = {"row_labels": store.row_labels(regions(sheets))}
    table9, close = (card(n, regions(sheets)) | labels for n in range(2))
    close |= {"worksheet": "Table 1.1", "title": "Absence by school type"}
    document = {"_id": ObjectId(), "filename": "Absence.xlsx"}
    pairs = [(document, close), (document, table9)]
    monkeypatch.setattr(
        discovery,
        "chances",
        AsyncMock(return_value=[Judgment(0.02, "r", "a"), Judgment(0.02, "r", "b")]),
    )
    # A row's name in a question about duties is no reason to offer the table of its figures.
    assert await discovery.candidates("What must schools in Darlington do?", pairs) == []
    # Naming a table brings it before Jev, who alone judges whether it holds the answer.
    assert await discovery.candidates("What does Table 9 say about Darlington?", pairs) == []
    monkeypatch.setattr(discovery, "chances", AsyncMock(side_effect=httpx.ConnectError("down")))
    with pytest.raises(httpx.ConnectError):
        await discovery.candidates("What must schools do?", pairs)


async def test_tables_are_offered_by_their_comparison(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = {"_id": ObjectId(), "filename": "Absence.xlsx"}
    pairs = [
        (
            document,
            {**card(0, regions(sheets)), "worksheet": sheet, "title": title, "row_labels": []},
        )
        for sheet, title in (("Table 2.3", "Some pupils"), ("Table 2.1", "All pupils"))
    ]
    monkeypatch.setattr(
        discovery,
        "chances",
        AsyncMock(return_value=[Judgment(0.85, "r", "a"), Judgment(0.8, "r", "b")]),
    )
    compared = AsyncMock(return_value=[0.1, 0.9])
    monkeypatch.setattr(discovery, "best", compared)
    chosen = await discovery.candidates("How much absence was illness?", pairs)
    assert [found["worksheet"] for _, found in chosen] == ["Table 2.1", "Table 2.3"]


async def test_one_table_is_compared_with_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discovery, "decide", AsyncMock(side_effect=AssertionError))
    assert await discovery.best("Which?", [{"title": "Only"}]) == [1.0]
    assert await discovery.best("Which?", []) == []


def kept(tables: list[Table]) -> dict[str, compare.Worksheet]:
    """The tables as a version stores them, read back as the comparison reads them."""
    cards = [card(at, table) for at, table in enumerate(tables)]
    return compare.worksheets(cards, store.stored(workbook(tables), [c["table"] for c in cards]))


def versions(old: list[Table], new: list[Table]) -> list[dict]:
    """The table changes between two versions holding each sheet's one table."""
    sheets = [{table.layout.worksheet for table in found} for found in (old, new)]
    return compare.changes(kept(old), kept(new), *sheets)


def counted(rows: list[list], name: str = "Sheet") -> Table:
    return plain_table(grid(rows, name))


def test_a_new_version_reports_its_table_changes_value_by_value() -> None:
    old = counted([["Area", "Pupils"], ["Leeds", 5], ["York", 3], ["Hull", 4]], "Counts")
    new = counted([["Area", "Pupils"], ["Leeds", 5], ["York", 7], ["Bath", 2]], "Counts")
    rows = [["Title"], ["Staff"], ["Area", "Staff"], ["Leeds", 9], ["York", 8]]
    staff = plain_table(grid(rows, "Staff"), "A", (3,), "A3:B5")
    found = versions([old], [new, staff])
    summary = {(c["kind"], c["summary"], c["before"], c["after"]) for c in found}
    assert summary == {
        ("changed", "Counts · York · Pupils", "3", "7"),
        ("added", "Counts · Bath", None, "Pupils: 2"),
        ("removed", "Counts · Hull", "Pupils: 4", None),
        ("added", "Staff", None, "Title Staff"),
    }
    assert versions([new, staff], [new]) == [
        {
            "kind": "removed",
            "summary": "Staff",
            "before": "Title Staff",
            "after": None,
            "page": 1,
            "worksheet": "Staff",
        }
    ]


def test_a_removed_row_is_found_on_the_previous_versions_page() -> None:
    first = counted([["Area", "Pupils"], ["Leeds", 5], ["York", 3]], "Counts")
    counts = counted([["Area", "Pupils"], ["Leeds", 5]], "Counts")
    cover = counted([["Area", "Pupils"], ["Hull", 1]], "Cover")
    items = versions([first], [cover, counts])
    assert [item["page"] for item in items if item["kind"] == "removed"] == [1]


def test_the_same_workbook_twice_has_no_table_changes(sheets: dict) -> None:
    tables = [specified(sheets, name) for name in SPECIFIED]
    assert versions(tables, tables) == []


def test_text_below_a_specified_table_becomes_its_notes(sheets: dict) -> None:
    table = specified(sheets, "Table 3.1").layout
    assert "A" not in table.values and table.last_row == 22
    assert any("Number of enrolments in 2017/18" in note for note in table.notes)


def test_unusual_numbers_and_wide_sheets_neither_crash_nor_stall() -> None:
    long = "9" * 400
    sheet = spreadsheets.read(f"Name,Value\nB, 12 \nC,3\nA,{long}\n".encode(), "csv")[0]
    values = {cell.coordinate: cell.value for row in sheet.rows for cell in row}
    assert values["B2"] == 12 and values["B4"] == long
    assert laid(sheet).values == {"B": "Value"}
    assert not is_number(spreadsheets.Cell("A1", Decimal("sNaN"), "sNaN"))
    wide = grid([["Name", "Value"], ["A", 1], ["B", 2]])
    wide.rows.append([spreadsheets.Cell(f"{get_column_letter(16384)}10000", "far", "far")])
    wide.merged = ["A1:XFD1048576"]
    started = time.monotonic()
    assert laid(wide, cell_range="A1:B3").last_row == 3
    assert time.monotonic() - started < 2


def test_merged_header_rows_name_each_column_and_the_label_header_above() -> None:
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
    raised = laid(sheet, header_rows=(1, 2, 3))
    assert raised.values == {"B": "2020 / Q1", "C": "2020 / Q2", "D": "2021 / Q1", "E": "2021 / Q2"}
    assert raised.labels["A"] == "Region" and sorted(raised.rows) == [4, 5]


def test_an_outer_heading_column_labels_the_rows_but_not_the_total() -> None:
    found = laid(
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
        ),
        "AB",
    )
    table = Table(found, "", "", named(found), {}, {7}, set())
    names = {c.letter: c.name for c in table.columns}
    by_row = {r["_row"]: r for r in records(table)}
    assert by_row[4][names["A"]] == "NORTH" and by_row[6][names["A"]] == "SOUTH"
    assert by_row[7][names["A"]] == "Grand total" and by_row[7][names["B"]] is None


def test_a_version_diff_pairs_repeated_labels_and_ignores_blank_cells() -> None:
    old = counted([["Area", "Pupils"], ["North", 1], ["North", 2], ["North", 3], ["South", 4]])
    new = counted([["Area", "Pupils"], ["North", 1], ["North", 3], ["South", 4]])
    assert [(c["kind"], c["summary"]) for c in versions([old], [new])] == [
        ("removed", "Sheet · North (row 3)")
    ]
    wider = counted(
        [["Area", "Pupils", "Staff"], ["North", 1, None], ["South", 4, 2], ["East", 5, 3]]
    )
    narrow = counted([["Area", "Pupils"], ["North", 1], ["South", 4], ["East", 5]])
    # A new column's blank cell is no change, while its filled cells are.
    assert [c["summary"] for c in versions([narrow], [wider])] == [
        "Sheet · South · Staff",
        "Sheet · East · Staff",
    ]


def test_a_kept_worksheet_divided_into_other_tables_still_reports_its_changes() -> None:
    old = counted([["Area", "Pupils"], ["Leeds", 5], ["York", 3]], "Counts")
    rows = [["Area", "Pupils"], ["Leeds", 5], ["York", 7], [None], ["City", "Budget"], ["Bath", 9]]
    sheet = grid(rows, "Counts")
    first = plain_table(sheet, cell_range="A1:B3")
    second = plain_table(sheet, header_rows=(5,), cell_range="A5:B6")
    first.layout.region, second.layout.region = "table 1", "table 2"
    changes = versions([old], [first, second])
    found = {(c["kind"], c["summary"], c["before"], c["after"]) for c in changes}
    assert found == {
        ("changed", "Counts · York · Pupils", "3", "7"),
        ("added", "Counts · Bath", None, "Budget: 9"),
    }


def test_a_column_another_reading_labels_otherwise_is_no_change() -> None:
    rows = [["Area", "Pupils"], ["Leeds", 5], ["York", 3]]
    old, new = counted(rows), counted(rows)
    new.columns = [dataclasses.replace(column, label="Enrolled") for column in new.columns]
    assert versions([old], [new]) == []


def test_a_version_diff_shares_its_list_fairly_and_in_document_order() -> None:
    first = [["Area", "Pupils"], *([f"A{n}", n] for n in range(150))]
    busy = counted(first, "Busy")
    edited = counted([first[0], *([name, value + 1] for name, value in first[1:])], "Busy")
    quiet = counted([["Area", "Pupils"], ["Leeds", 5], ["York", 3]], "Quiet")
    changed = counted([["Area", "Pupils"], ["Leeds", 6], ["York", 3]], "Quiet")
    found = versions([busy, quiet], [edited, changed])
    summaries = [c["summary"] for c in found]
    assert summaries[:2] == ["Busy · A0 · Pupils", "Busy · A1 · Pupils"]
    assert summaries[compare.MAX_SHEET_CHANGES] == "Busy · 130 more changes"
    assert summaries[-1] == "Quiet · Leeds · Pupils"


def test_labels_rewritten_as_text_are_reported_as_replaced_rows() -> None:
    numbers = counted([["Rule", "Limit"], ["Taxi", 150], ["Hotel", 900]], "Rules")
    taxi = "Taxi, allowed after nine in the evening or when carrying equipment"
    words = counted([["Rule", "Limit"], [taxi, 150], ["Hotel", 900]], "Rules")
    found = {(c["kind"], c["summary"]) for c in versions([numbers], [words])}
    assert found == {("removed", "Rules · Taxi"), ("added", f"Rules · {taxi}")}


async def test_table_changes_need_two_spreadsheets_and_read_their_stored_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    previous = {"_id": ObjectId(), "source_format": "pdf"}
    document = {"_id": ObjectId(), "source_format": "xlsx"}
    assert await compare.table_changes(previous, document, set(), {"Counts"}) == []
    old = counted([["Area", "Pupils"], ["Leeds", 5]], "Counts")
    new = counted([["Area", "Pupils"], ["Leeds", 6]], "Counts")
    records_by_id = {previous["_id"]: [card(0, old)], document["_id"]: [card(0, new)]}
    files = {str(previous["_id"]): workbook([old]), str(document["_id"]): workbook([new])}

    async def find_one(query: dict, _: dict) -> dict:
        return {"tables": records_by_id[query["_id"]]}

    monkeypatch.setattr(compare, "documents", SimpleNamespace(find_one=find_one))
    monkeypatch.setattr(compare.storage, "get_file", AsyncMock(side_effect=lambda i, _: files[i]))
    previous["source_format"] = "xlsx"
    [item] = await compare.table_changes(previous, document, {"Counts"}, {"Counts"})
    assert (item["summary"], item["before"], item["after"]) == ("Counts · Leeds · Pupils", "5", "6")


def test_row_labels_are_phrases_in_sheet_order_up_to_their_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    long = "State funded primary secondary and special schools"
    rows = [["Area", "Pupils"], ["Zeta (2019)", 1], [long, 2], ["Total", 3], ["Alpha", 4]]
    found = laid(grid(rows))
    table = Table(found, "", "", named(found), {}, set(), set())
    assert store.row_labels(table) == ["zeta 2019", long.lower(), "total", "alpha"]
    monkeypatch.setattr(store, "ROW_LABELS", 2)
    assert store.row_labels(table) == ["zeta 2019", long.lower()]


def test_a_large_table_is_stored_in_seconds() -> None:
    rows = [["Area", "Pupils", "Staff"], *([f"Area {n}", n, n * 2] for n in range(20_000))]
    found = laid(grid(rows))
    table = Table(found, "", "", named(found), {}, set(), set())
    started = time.monotonic()
    data = workbook([table])
    assert time.monotonic() - started < 10
    workspace = sandbox.Workspace({"a1": sandbox.Source(data, "t0")})
    try:
        assert workspace.run("SELECT count(*) FROM a1")["rows"] == [[20_000]]
    finally:
        workspace.close()


def test_a_column_without_a_header_is_named_by_its_letter() -> None:
    found = laid(grid([["North", 1, 2], ["South", 3, 4]]), header_rows=())
    assert [c.name for c in named(found)] == ["column_a", "column_b", "column_c"]
    assert structure.slug("2019 (1)") == "c_2019"


def test_an_edited_or_added_data_row_reaches_only_the_table_diff() -> None:
    rows = [["Area", "Pupils\non roll"], ["Leeds", 5], ["York", 3], ["Hull", 4]]
    old, longer = grid(rows, "Counts"), grid([*rows, ["Bath", 2]], "Counts")
    new = grid([*rows[:2], ["York", 7], rows[3]], "Counts")
    passages = {
        chunk_sheets([sheet], {("Counts", ""): inputs(sheet)})[0]["text"]
        for sheet in (old, new, longer)
    }
    head = (
        '<thead><tr><th scope="col">Area</th><th scope="col">Pupils<br/>on roll</th></tr></thead>'
    )
    assert passages == {f"<h1>Counts</h1>\n<table>{head}</table>"}
    [found] = versions([plain_table(old)], [plain_table(new)])
    assert (found["before"], found["after"]) == ("3", "7")


def test_each_column_title_is_a_cell_of_its_own_whatever_signs_it_prints() -> None:
    sheet = grid([["Area", "Pupils | staff <5"], ["Leeds", 5], ["York", 3]], "Counts")
    [passage] = chunk_sheets([sheet], {("Counts", ""): inputs(sheet)})
    assert '<th scope="col">Pupils | staff &lt;5</th>' in passage["text"]


MERGED = [["Area", "Pupils", None, "Rate"], [None, 2024, 2025, None], ["Leeds", 5, 6, 1.5]]


def merged_sheet() -> spreadsheets.Sheet:
    found = grid(MERGED, "Counts")
    found.merged = ["A1:A2", "B1:C1", "D1:D2"]
    return found


def test_a_tables_passage_states_its_header_rows_as_the_sheet_prints_them() -> None:
    found = merged_sheet()
    table = plain_table(found, header_rows=(1, 2))
    [passage] = chunk_sheets([found], {("Counts", ""): index.search_inputs(0, table)})
    assert (
        '<table><thead><tr><th rowspan="2" scope="col">Area</th>'
        '<th colspan="2" scope="col">Pupils</th><th rowspan="2" scope="col">Rate</th></tr>'
        '<tr><th scope="col">2024</th><th scope="col">2025</th></tr></thead></table>'
    ) in passage["text"]
    assert "Columns:" not in passage["text"]


def test_a_tables_header_is_drawn_over_its_own_columns_alone() -> None:
    # A note below the table starts in column A, which the table itself does not hold.
    found = grid([[None, "Area", "Pupils"], [None, "Leeds", 5], ["Note: provisional."]])
    table = plain_table(found, labels="B", cell_range="B1:C2")
    passages = chunk_sheets([found], {("Sheet", ""): index.search_inputs(0, table)})
    head = '<thead><tr><th scope="col">Area</th><th scope="col">Pupils</th></tr></thead>'
    assert head in passages[0]["text"]


def test_a_title_merged_across_an_empty_column_heads_the_values_of_its_own_columns() -> None:
    # Column C holds no cell at all, as a sheet's spacer column, inside the merged title.
    found = grid([["Area", "Pupils", None, None], [None, 2024, None, 2025], ["Leeds", 5, None, 6]])
    found.merged = ["A1:A2", "B1:D1"]
    table = as_text(plain_table(found, header_rows=(1, 2)), "A")
    passages = chunk_sheets([found], {("Sheet", ""): index.search_inputs(0, table)})
    [rows] = [p for p in passages if p["kind"] == "rows"]
    said = [statements.said(s) for s in held(rows["text"]) if s["kind"] == "cell"]
    assert said == ["Leeds · Pupils · 2024: 5", "Leeds · Pupils · 2025: 6"]
    # The merged title covers its own two columns, never the empty one between them.
    assert [cell.columns for cell in chunking._rows(found, {1, 2}, {1})[1].written] == [
        (1,),
        (2, 4),
    ]


def test_a_row_passage_titles_each_value_by_its_header_rows_and_its_row_label() -> None:
    found = merged_sheet()
    table = as_text(plain_table(found, header_rows=(1, 2)), "A")
    passages = chunk_sheets([found], {("Counts", ""): index.search_inputs(0, table)})
    [rows] = [p for p in passages if p["kind"] == "rows"]
    assert '<tr><th scope="row">Leeds</th><td>5</td><td>6</td><td>1.5</td></tr>' in rows["text"]
    said = [statements.said(s) for s in held(rows["text"]) if s["kind"] == "cell"]
    assert said == ["Leeds · Pupils · 2024: 5", "Leeds · Pupils · 2025: 6", "Leeds · Rate: 1.5"]


def test_every_column_name_and_note_of_a_table_stands_whole_in_one_of_its_passages() -> None:
    asked = [f"{n}. How far do you agree that area {n} of your work is safe?" for n in range(199)]
    notes = [f"Note {n}: a long explanation. " + "It goes on. " * 15 for n in range(400)]
    rows = [["Area", *asked], ["Leeds", *range(199)], ["York", *range(199)]]
    rows += [[note.strip()] for note in notes]
    found = laid(sheet := grid(rows), cell_range="A1:GR3")
    table = Table(found, "Survey", "", named(found), {}, set(), set())
    passages = chunk_sheets([sheet], {("Sheet", ""): index.search_inputs(0, table)})
    assert all(len(p["seen"]) <= CHUNK_SIZE for p in passages) and len(passages) > 10
    texts = [p["text"] for p in passages]
    # A header wider than a passage is cut into bands, each repeating the label column's title.
    bands = [text for text in texts if "<thead>" in text]
    assert len(bands) > 1 and all('<th scope="col">Area</th>' in band for band in bands)
    assert all(text.count("<table>") == text.count("</table>") for text in texts)
    for whole in (*asked, *(note.strip() for note in notes)):
        assert sum(whole in text for text in texts) == 1
    # Each is the table's own, so a question about any part of them finds the table and its cells.
    assert {(p["kind"], p["table"], *p["cells"][:2]) for p in passages} == {
        ("table", "t0", "A1", "B1")
    }


def test_a_note_names_the_headings_its_mark_ends_in_the_table_search_passage() -> None:
    rows = [
        ["Reason", "Total"],
        ["Share of absent sessions (1):", None],
        ["Illness", 52.6],
        ["Rate of possible sessions (2):", None],
        ["Illness", 2.5],
        ["Provisional (p)", 1.1],
        [],
        ["(1) Of all sessions absent."],
        ["(2) Of possible sessions."],
        ["(10) Not marked anywhere."],
        ["p = provisional"],
        ["provisional figures can change."],
    ]
    table = plain_table(grid(rows), "A", cell_range="A1:B6")
    table.marks = {
        "Share of absent sessions (1):": ("Share of absent sessions", "Of all sessions absent"),
        "Rate of possible sessions (2):": ("Rate of possible sessions", "Of possible sessions"),
        "Provisional (p)": ("Provisional", "provisional"),
    }
    found = seen(index.search_inputs(0, table).notes).split("\n")
    notes = [line for line in found if "Note" in line]
    assert notes == [
        'Note on "Share of absent sessions": (1) Of all sessions absent.',
        'Note on "Rate of possible sessions": (2) Of possible sessions.',
        "Note: (10) Not marked anywhere.",
        'Note on "Provisional": p = provisional',
        "Note: provisional figures can change.",
    ]


def test_closing_while_a_query_is_prepared_stops_it_at_once(sheets: dict) -> None:
    workspace = sandbox.Workspace({"a1": sandbox.Source(workbook([regions(sheets)]), "t0")})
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
    found = specified(sheets, "Table 5.4").layout
    assert found.header_rows[0] == 7
    assert "Persistent absentees (2)" in found.values["E"]


def test_a_signalling_decimal_reads_as_non_finite() -> None:
    assert spreadsheets.shown(Decimal("sNaN"), "0.00")[0] == "sNaN [non-finite]"


def test_a_merged_range_is_recorded_once_and_a_range_outside_the_sheet_is_refused() -> None:
    meta: dict = {"merged": []}
    spreadsheets._merged("A1:B2", meta)
    spreadsheets._merged("A1:B2", meta)
    assert meta["merged"] == ["A1:B2"]
    for ref in ["A1:XFE2", "B2:A1", "not a range"]:
        with pytest.raises(ApiError):
            spreadsheets._merged(ref, meta)


def test_a_merged_label_name_just_above_a_headerless_table_names_its_column() -> None:
    sheet = grid([["Region"], [None]] + [[f"Area {n}", n, n + 1] for n in range(5)])
    sheet.merged = ["A1:A2"]
    assert laid(sheet, header_rows=(), cell_range="A3:C7").labels["A"] == "Region"


INDUSTRIES = [f"Manufacture of food, drink and tobacco products, group {n}" for n in range(4)]


@pytest.mark.parametrize("years", [1, 2, 3])
def test_long_names_stay_with_their_table_and_running_text_is_searched_once(years: int) -> None:
    rows = [["Year", "Industry", "Injuries"]]
    rows += [[2020 + y, name, y + n] for y in range(years) for n, name in enumerate(INDUSTRIES)]
    sheet = grid(rows, "Injuries")
    names = chunk_sheets([sheet], {("Injuries", ""): inputs(sheet, "AB")})
    assert [p["kind"] for p in names] == ["table"]
    texts = index.search_inputs(0, as_text(plain_table(sheet, "AB"), "B"))
    passages = chunk_sheets([sheet], {("Injuries", ""): texts})
    assert [p["kind"] for p in passages] == ["table", "rows"]
    assert passages[1]["cell_range"] == "A2:C5"
    assert all(name in passages[1]["text"] for name in INDUSTRIES)


def test_repeated_boilerplate_is_searched_once_and_each_distinct_text_once() -> None:
    standard = "Staff trained and supervised, equipment inspected before each use"
    special = {4: "Guard fitted to the saw and checked weekly by the workshop lead", 9: ""}
    special[9] = "Spill kit kept beside the chemical store and restocked after use"
    rows = [["Hazard", "Control", "Risk"]]
    rows += [[f"Hazard {n}", special.get(n, standard), n % 3] for n in range(1, 13)]
    sheet = grid(rows, "Register")
    found = laid(sheet, "AB")
    assert text_rows(found, {"B"}) == {2, 5, 10}
    texts = index.search_inputs(0, as_text(plain_table(sheet, "AB"), "B"))
    passages = chunk_sheets([sheet], {("Register", ""): texts})
    assert [p["cell_range"] for p in passages[1:]] == ["A2:C2", "A5:C5", "A10:C10"]
    assert all(p["text"].startswith(heading(found)) for p in passages[1:])


def test_worksheet_text_and_table_contexts_are_extracted_but_table_rows_are_not() -> None:
    notes = grid([["Notes"], ["Figures for 2025/26 are provisional and revised next year."]])
    numbers = grid([["", ""], [1, 2], [3, 4]], "Numbers")
    table = grid([["Area", "Pupils"], ["Leeds", 5], ["York", 3]], "Counts")
    passages = chunk_sheets([notes, numbers, table], {("Counts", ""): inputs(table)})
    assert [(p["worksheet"], p["kind"]) for p in passages] == [
        ("Sheet", "text"),
        ("Numbers", "rows"),
        ("Counts", "table"),
    ]


def test_a_value_whose_format_is_not_understood_has_no_displayed_text() -> None:
    sheet = grid([["Item", "Cost"]] + [[f"Item {n}", n * 1000] for n in range(4)])
    sheet.rows[1][1].text, sheet.rows[1][1].rendered = "0 [format: 0.00E+00]", False
    found = laid(sheet)
    rows = records(Table(found, "Costs", "", named(found), {}, set(), set()))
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
    found = laid(spreadsheets.read(buffer.getvalue(), "xlsx")[0])
    table = Table(found, "Sales", "", named(found), {}, set(), set())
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


def report_tables(sheet: spreadsheets.Sheet, named: bool) -> list[Table]:
    """The report's two tables as a specification gives them."""
    ranges = (("A1:B6", "D1:E6"), (1, 1)) if named else (("A3:B8", "A10:B15"), (3, 10))
    columns = [("A", "Item", "Sales"), ("D" if named else "A", "City", "Budget")]
    specs = [
        table_specs.table(
            cell_range,
            [
                table_specs.role(letter, "category", label),
                table_specs.role(chr(ord(letter) + 1), "count", value),
            ],
            header_rows=[header],
        )
        for cell_range, header, (letter, label, value) in zip(*ranges, columns, strict=True)
    ]
    return table_specs.read(sheet, *specs)


@pytest.mark.parametrize("named", [False, True])
def test_two_tables_on_one_sheet_keep_their_own_rows_and_headers(named: bool) -> None:
    [sheet] = two_tables(named)
    first, second = report_tables(sheet, named)
    assert (first.layout.region, second.layout.region) == (
        ("Sales", "Budget") if named else ("table 1", "table 2")
    )
    rows = records(first)
    assert [row["item_a"] for row in rows] == ITEMS
    assert [row["sales_b"] for row in rows] == [100, 101, 102, 103, 104]
    city, budget = [c.name for c in second.columns]
    assert {row[city]: row[budget] for row in records(second)}["Jakarta"] == 900
    if not named:
        assert first.layout.title == ["Sales report"]


def test_a_title_that_opens_with_a_sign_starts_no_quotation_in_its_passages() -> None:
    found = plain_table(grid([["Area", "Staff"], ["North", 4]])).layout
    found.title = ["> 7 days absent"]
    assert "> 7 days absent" in seen(lead(found)).splitlines()
    assert "> 7 days absent" in seen(heading(found)).splitlines()


def test_each_table_has_its_own_passage_range_and_its_change_names_the_worksheet() -> None:
    [old] = two_tables(named=False)
    tables = report_tables(old, named=False)
    contexts = {
        ("Report", t.layout.region): index.search_inputs(n, t) for n, t in enumerate(tables)
    }
    passages = chunk_sheets(index.slices([old], tables), contexts)
    assert [p["cell_range"] for p in passages] == ["A1:B8", "A10:B15"]
    # Each is found by its own passage, which names the table its card and its rows are kept under.
    assert [p["table"] for p in passages] == [card(n, t)["table"] for n, t in enumerate(tables)]
    assert "jakarta" in passages[1]["row_labels"] and "jakarta" not in passages[0]["row_labels"]
    [new] = two_tables(named=False)
    budget = next(cell for row in new.rows for cell in row if cell.coordinate == "B11")
    budget.value, budget.text = 950, "950"
    changes = versions(tables, report_tables(new, named=False))
    assert [item["summary"] for item in changes] == ["Report · Jakarta · Budget"]


def test_an_unrendered_value_still_compares() -> None:
    rows = [["Region", "Q2"], ["East", 5], ["West", 6]]
    old, edited = grid(rows, "S1"), grid([*rows[:2], ["West", 7]], "S1")
    for sheet in (old, edited):
        for cell in [c for row in sheet.rows for c in row if c.coordinate == "B3"]:
            cell.rendered = False
    [item] = versions([plain_table(old)], [plain_table(edited)])
    assert (item["summary"], item["before"], item["after"]) == ("S1 · West · Q2", "6.0", "7.0")


def test_cards_lose_their_samples_to_fit_the_document_or_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = plain_table(grid([["Area", "Pupils"], *([f"Area number {n}", n] for n in range(9))]))
    [whole] = index._fitted([table])
    assert "cut" not in whole and whole["samples"]
    monkeypatch.setattr(index, "MAX_CARDS_BYTES", len(bson.encode({"tables": [whole]})) - 1)
    [trimmed] = index._fitted([table])
    assert trimmed == {**whole, "samples": [], "cut": True}
    monkeypatch.setattr(index, "MAX_CARDS_BYTES", 10)
    with pytest.raises(ApiError, match="more or wider tables"):
        index._fitted([table])


@pytest.mark.parametrize(
    ("value", "places", "read"),
    [
        (16.07125, 1, 16.1),
        (8.2481, 1, 8.2),
        (0.0312, 1, 0.0312),
        (3.4, 0, 3.4),
        (0.1234, None, 0.1234),
    ],
)
def test_a_result_reads_as_its_column_shows_without_losing_the_value(
    value: float, places: int | None, read: float
) -> None:
    assert display.readable(value, places) == read


def test_a_query_lists_the_sheet_rows_it_read_beside_each_result_or_in_all() -> None:
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE a1 AS SELECT * FROM (VALUES (8, 'Construction', 18), (9, 'Construction', 50),"
        " (10, 'Farming', 23)) t(_row, industry, deaths)"
    )

    def read(sql: str, each: bool) -> list[tuple] | None:
        tree = json.loads(connection.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
        found = sandbox.reading(tree, each, ["_row"])
        if found is None:
            return None
        rebuilt = connection.execute("SELECT json_deserialize_sql(?)", [json.dumps(found[1])])
        return connection.execute(rebuilt.fetchone()[0]).fetchall()

    # A selection keeps its own order and limit, with each result row's sheet row beside it.
    top = "SELECT deaths AS most FROM a1 WHERE industry = 'Construction' ORDER BY most DESC LIMIT 1"
    assert read(top, each=True) == [(50, 9)]
    # A calculation, grouped or not, lists the rows it was worked out from.
    assert read("SELECT sum(deaths) FROM a1 WHERE industry ILIKE '%constr%'", each=False) == [
        (8,),
        (9,),
    ]
    assert len(read("SELECT industry, sum(deaths) FROM a1 GROUP BY industry", each=False)) == 3
    joined = "SELECT x.deaths FROM a1 x JOIN a1 y ON x._row = y._row"
    assert read(joined, each=True) is None


@pytest.mark.parametrize(
    ("value", "places", "written"),
    [(4.02882, 1, "4.0"), (16.07125, 1, "16.1"), (0.0312, 1, "0.0312"), (3.4, 0, "3.4")],
)
def test_a_result_reaches_the_model_with_the_decimals_its_column_shows(
    value: float, places: int, written: str
) -> None:
    assert display.spelled(value, {"role": "value", "places": places}, places) == written


def test_values_of_one_measure_that_differ_but_show_as_one_take_the_decimals_that_part_them() -> (
    None
):
    def column(name: str, label: str, kind: str = "percent") -> dict:
        places = 0 if kind == "count" else 1
        return {"name": name, "role": "value", "type": kind, "label": label, "places": places}

    columns = [
        {"name": "area", "role": "label"},
        column("rate_2018", "Unauthorised absence"),
        column("rate_2019", "Unauthorised absence"),
        column("overall", "Overall absence"),
        column("pupils", "Pupils", "count"),
    ]
    rows = [
        ["North East", 1.36092, 1.41286, 5.0208, 179170.0],
        ["Yorkshire and the Humber", 1.2, 1.3, 4.95567, 179170.0],
        ["London", 1.1, 1.0, 4.7, 412607.0],
    ]
    names = [c["name"] for c in columns]
    shown = [
        [display.spelled(v, c, p) for v, c, p in zip(row, columns, places, strict=True)]
        for row, places in zip(rows, display.places(columns, rows, names), strict=True)
    ]
    assert shown == [
        ["North East", "1.36", "1.41", "5.02", "179,170"],
        ["Yorkshire and the Humber", "1.2", "1.3", "4.96", "179,170"],
        ["London", "1.1", "1.0", "4.7", "412,607"],
    ]


def test_a_mixed_column_writes_each_value_at_its_own_decimals() -> None:
    column = {"name": "value", "role": "value", "places": 1, "type": "mixed"}
    names = ["value", "value_shown"]
    for value, shown, written in [(21214.0, "21,214", "21,214"), (5.4899, "5.5", "5.5")]:
        places = display.cell_places(column, [value, shown], names)
        assert display.spelled(value, column, places) == written


def test_displayed_numbers_a_computed_query_selects_are_their_value_columns() -> None:
    def stored(name: str, period: str) -> dict:
        return {"name": name, "type": "percent", "label": "Overall absence", "unit": "percent"} | {
            "period": period,
            "places": 1,
            "header": name,
            "letter": "C",
            "hidden": False,
        }

    found_card = {
        "title": "Table 1",
        "worksheet": "1a",
        "page": None,
        "columns": [
            {"name": "school_type", "type": "category", "label": "School type", "unit": ""}
            | {"period": "", "places": None, "header": "", "letter": "A", "hidden": False},
            stored("value_2014_15", "2014/15"),
            stored("value_2018_19", "2018/19"),
            stored("value_2016_17", "2016/17"),
            stored("mixed_2016_17", "2016/17") | {"type": "mixed", "places": None},
            stored("mixed_2018_19", "2018/19") | {"type": "mixed", "places": None},
        ],
    }
    origins = (
        [
            {"table": "a1", "column": name, "aggregate": None}
            for name in ("school_type", "value_2014_15_shown", "value_2018_19_shown")
        ]
        + [None]
        + [
            {"table": "a1", "column": f"{name}_shown", "aggregate": None}
            for name in ("value_2016_17", "mixed_2016_17", "mixed_2018_19")
        ]
    )
    result = {
        "columns": ["school_type", "early", "late", "change", "suppressed", "agree", "differ"],
        "rows": [
            ["Primary", "4.0", "4.0", 0.0, "x", "4.0", "21"],
            ["Special", "9.4", "1,010.1", 0.7, "5.0", "9.4", "9.4"],
        ],
        "origins": origins,
        "truncated": False,
        "limited": False,
        "sorted_by": "",
    }
    found = queries.computed({"a1": found_card}, result)
    described = {c["name"]: (c["role"], c["period"], c["places"]) for c in found["columns"]}
    assert described["early"] == ("value", "2014/15", 1) and described["late"][1] == "2018/19"
    # Text that is not all numbers, such as a suppression mark, stays as written.
    assert described["suppressed"][0] == "label"
    # A mixed column's cells count as one measure only when they show the same decimals.
    assert described["agree"] == ("value", "2016/17", 1) and described["differ"][0] == "label"
    assert found["rows"][1][:3] == ["Special", 9.4, 1010.1] and found["rows"][0][4] == "x"
    turned = datasets.by_period(datasets.prepared(found | {"key": "q1"}))
    assert turned is not None
    assert [row["period"] for row in turned["rows"]] == ["2014/15", "2018/19", "2016/17"]


@pytest.mark.parametrize(
    ("rows", "note"),
    [
        (100, None),
        (152, "the first 100 of 152 rows, and a visual of this query draws them all"),
        (301, "more than 300 rows, which no visual can draw"),
    ],
)
async def test_a_model_reads_a_hundred_rows_of_a_result_its_visual_draws_whole(
    rows: int, note: str | None
) -> None:
    texts = {"header": "", "unit": "", "period": "", "label": ""}
    columns = [
        {**texts, "name": "area", "type": "category"},
        {**texts, "name": "rate", "type": "percent"},
    ]
    records = [{"_row": n, "area": f"Area {n}", "rate": n + 0.5} for n in range(rows)]
    table = {"passage": 1, "columns": columns, "records": records, "title": "", "worksheet": None}
    session = queries.TableSession({"p1": ({"_id": "d", "filename": "a.pdf"}, table)})
    results: dict[str, dict] = {}
    try:
        reply = json.loads(
            await session.run_sql({"sql": "SELECT _row, area, rate FROM p1"}, results, [])
        )
    finally:
        await session.close()
    assert len(reply["rows"]) == 100 and reply["truncated"] == (rows > 100)
    assert (note in reply["note"]) if note else "note" not in reply
    [found] = results.values()
    assert len(found["rows"]) == min(rows, 300) and found["truncated"] == (rows > 300)
    # The answer's model never read the last rows, so their numbers are no evidence for its prose.
    assert {"99.5", "100.5"} & grounding.allowed("", results) == {"99.5"}


def test_displayed_text_beside_its_own_value_is_no_second_value() -> None:
    texts = {"header": "", "unit": "", "period": "", "label": "", "places": 1}
    columns = [
        {**texts, "name": name, "type": kind}
        for name, kind in (("kind", "category"), ("year", "period"), ("deaths", "count"))
    ]
    table = {"columns": columns}
    names = ["kind", "year", "deaths", "deaths_shown"]

    def found(texts: list[str]) -> dict:
        cells = [("Fall", "2023", 1400.0), ("Fall", "2024", 5.0), ("Hit", "2023", 3.0)]
        result = {
            "columns": names,
            "rows": [[*cell, text] for cell, text in zip(cells, texts, strict=True)],
            "origins": [{"table": "p1", "column": name, "aggregate": None} for name in names],
            "truncated": False,
            "limited": False,
            "sorted_by": "",
        }
        return queries.computed({"p1": table}, result)

    shown = found(["1,400", "5", "3"])
    assert shown["columns"][3]["role"] == "shown"
    assert list(datasets.with_turns({"q": datasets.prepared(shown | {"key": "q"})})) == [
        "q",
        "q_by_kind",
    ]
    # A join can read the text from another row than the value, which is a value of its own.
    assert found(["999", "5", "3"])["columns"][3]["role"] == "value"


@pytest.mark.parametrize(
    ("chosen", "grouped"),
    [
        ("metric, rate", True),
        ("metric, row_group, rate", True),
        ("school, metric, row_group, rate", True),
        # The labels or their filter tell the rows apart already.
        ("school, metric, rate, _row FROM p1 WHERE metric = 'Pupils'", False),
        ("metric, rate FROM p1 WHERE row_group = 'Missed'", False),
        # Nor does a group the alike rows share.
        ("metric, rate FROM p1 WHERE metric = 'Alike'", False),
    ],
)
async def test_rows_their_labels_leave_alike_come_with_their_group(
    chosen: str, grouped: bool
) -> None:
    texts = {"header": "", "unit": "", "period": "", "label": ""}
    columns = [
        {**texts, "name": "school", "type": "category"},
        {**texts, "name": "metric", "type": "category"},
        {**texts, "name": "rate", "type": "percent"},
    ]
    cells = [
        ("Missed", "Primary", "Overall", 15.2),
        ("Share", "Primary", "Overall", 28.5),
        (None, "Primary", "Pupils", 20),
        (None, "Special", "Pupils", 5),
        ("Missed", "Primary", "Alike", 1),
        ("Missed", "Primary", "Alike", 2),
    ]
    records = [
        {"_row": n, "row_group": group, "school": school, "metric": metric, "rate": rate}
        for n, (group, school, metric, rate) in enumerate(cells, 1)
    ]
    table = {"passage": 1, "columns": columns, "records": records, "title": "", "worksheet": ""}
    session = queries.TableSession({"p1": ({"_id": "d", "filename": "a.pdf"}, table)})
    sql = f"SELECT {chosen}" if "FROM" in chosen else f"SELECT {chosen} FROM p1"
    try:
        found = await session.query(sql, {}, [])
    finally:
        await session.close()
    names = [column["name"] for column in found["columns"]]
    assert names.count("row_group") == int(grouped)
    if grouped:
        assert [row[names.index("row_group")] for row in found["rows"][:2]] == ["Missed", "Share"]


async def test_a_join_that_selects_the_row_number_keeps_it_out_of_its_values() -> None:
    texts = {"header": "", "unit": "", "period": "", "label": ""}
    columns = [
        {**texts, "name": "kind", "type": "category"},
        {**texts, "name": "year", "type": "period"},
        {**texts, "name": "deaths", "type": "count"},
    ]
    cells = [("Fall", "2023", 400), ("Fall", "2024", 500), ("Hit", "2023", 300), ("Hit", "2024", 2)]
    records = [
        {"_row": 2000 + n, "kind": kind, "year": year, "deaths": deaths}
        for n, (kind, year, deaths) in enumerate(cells)
    ]
    table = {"passage": 1, "columns": columns, "records": records, "title": "", "worksheet": None}
    session = queries.TableSession({"p1": ({"_id": "d", "filename": "a.pdf"}, table)})
    sql = (
        "WITH t AS (SELECT kind, SUM(deaths) AS total FROM p1 GROUP BY kind) "
        "SELECT p1._row AS number, p1.year, p1.kind, p1.deaths, t.total "
        "FROM p1 JOIN t USING (kind) ORDER BY p1._row"
    )
    try:
        found = await session.query(sql, {}, [])
    finally:
        await session.close()
    assert found["mode"] == "computed"
    assert {c["name"]: c["role"] for c in found["columns"]}["number"] == "row"
    turned = datasets.with_turns({found["key"]: datasets.prepared(found)})
    assert turned[f"{found['key']}_by_kind"]["rows"] == [
        {"year": "2023", "Fall": "400", "Hit": "300"},
        {"year": "2024", "Fall": "500", "Hit": "2"},
    ]


def test_a_named_mark_is_cut_from_every_label_text_of_its_column_it_ends() -> None:
    rows = [["Year", "Sales"], ["2023/24", 5], ["2024/25r", 6], ["2025/26 [Note 2]", 7]]
    found = laid(grid([*rows, ["North (2):", 8], ["North (2)", 9]]))

    def mark(text: str, note: str = "") -> structure.Mark:
        return structure.Mark(letter="A", mark=text, note=note)

    marks = [mark("r", "revised"), mark("[Note 2]"), mark("(2)"), mark("(2):", "rounded")]

    def cut(marks: list[structure.Mark], found: structure.Layout) -> dict:
        read, faults = structure._marked(table("A1:B6", [], marks=marks), found)
        if faults:
            raise ValueError(*faults)
        return read

    assert cut(marks, found) == {
        "2024/25r": ("2024/25", "revised"),
        "2025/26 [Note 2]": ("2025/26", ""),
        "North (2)": ("North", ""),
        "North (2):": ("North", "rounded"),
    }
    absent = structure.Mark(letter="A", mark="p", note="provisional")
    header = structure.Mark(letter="B", mark="(1)", note="")
    with pytest.raises(ValueError, match=r"p in A, which ends texts of no column\.$"):
        cut([mark("r"), absent, header], found)
    assert cut([header], found) == {}
    colon = laid(grid([*rows, ["South (3):", 8]]))
    elsewhere = structure.Mark(letter="C", mark="(3)", note="small")
    assert cut([elsewhere], colon) == {"South (3):": ("South", "small")}


def test_a_parent_is_a_label_column_left_of_its_column() -> None:
    found = laid(
        grid([["Group", "Ethnicity", "Rate"], ["White", "British", 5.5], ["", "Irish", 6.5]]), "AB"
    )

    def role(letter: str, kind: str, parent: str = "") -> structure.ColumnRole:
        return structure.ColumnRole(
            letter=letter,
            name=f"c_{letter.lower()}",
            type=kind,
            label=letter,
            unit="",
            period="",
            parent=parent,
        )

    good = [role("A", "category"), role("B", "category", "A"), role("C", "percent")]
    assert [c.parent for c in structure._checked(good, [], found, {})] == ["", "A", ""]
    wrong = [role("A", "category", "B"), role("B", "category"), role("C", "percent")]
    with pytest.raises(ValueError, match="left of its column, which A lack"):
        structure._checked(wrong, [], found, {})


@contextlib.contextmanager
def tempfile_database(data: bytes) -> Iterator[duckdb.DuckDBPyConnection]:
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "t.duckdb")
        Path(path).write_bytes(data)
        with duckdb.connect(path, read_only=True) as connection:
            yield connection


def _ethnic_table() -> Table:
    found = laid(
        grid(
            [
                ["Group", "Ethnicity", "Rate 2018", "Rate 2019", "Pupils 2019"],
                ["White", None, 5.0, 5.5, 100],
                [None, "British (1)", 4.0, 4.5, 60],
                [None, "Irish", 6.0, 6.5, 40],
                ["All pupils", None, 5.0, 5.5, 100],
            ]
        ),
        "AB",
    )
    columns = [
        Column("A", "broad", "Group", "category", "Broad group"),
        Column("B", "ethnicity", "Ethnicity", "category", "Ethnicity", parent="A"),
        Column("C", "rate_2018", "Rate 2018", "percent", "Absence rate", "", "2018"),
        Column("D", "rate_2019", "Rate 2019", "percent", "Absence rate", "", "2019"),
        Column("E", "pupils_2019", "Pupils 2019", "count", "Pupils", "", "2019"),
    ]
    marks = {"British (1)": ("British", "Includes Gypsy and Roma")}
    return Table(found, "Absence", "", columns, {}, {5}, {2}, marks=marks)


def test_a_table_over_periods_is_stored_with_a_row_per_period() -> None:
    with tempfile_database(workbook([_ethnic_table()])) as connection:
        found = connection.execute(
            "SELECT _row, broad, ethnicity, period, absence_rate, pupils FROM t0"
        ).fetchall()
    assert found == [
        (2, "White", None, "2018", 5.0, None),
        (2, "White", None, "2019", 5.5, 100.0),
        (3, "White", "British", "2018", 4.0, None),
        (3, "White", "British", "2019", 4.5, 60.0),
        (4, "White", "Irish", "2018", 6.0, None),
        (4, "White", "Irish", "2019", 6.5, 40.0),
        (5, "All pupils", None, "2018", 5.0, None),
        (5, "All pupils", None, "2019", 5.5, 100.0),
    ]


def test_each_filled_cell_of_a_real_sheet_is_stored_once(sheets: dict) -> None:
    table = regions(sheets)
    values = [column for column in table.columns if column.kind == "value"]
    for at, column in enumerate(values):
        column.label, column.period = f"Measure {at // 2}", ("2018", "2019")[at % 2]
    wide = {
        (row["_row"], c.letter): (row[c.name], row[f"{c.name}_shown"])
        for row in records(table)
        for c in values
        if row[c.name] is not None or row[f"{c.name}_shown"] is not None
    }
    found = observations.observed(table)
    stored = [
        ((row["_row"], letters[row["period"]]), (row[name], row[f"{name}_shown"]))
        for row in found.rows
        for name, letters in found.letters.items()
        if row[name] is not None or row[f"{name}_shown"] is not None
    ]
    assert len(stored) == len(wide) > 100 and dict(stored) == wide


def test_a_total_passes_no_label_to_the_rows_below_it() -> None:
    table = _ethnic_table()
    table.total_rows, table.subtotal_rows = {2}, set()
    assert [row["broad"] for row in observations.observed(table).rows[2:4]] == [None, None]


def _kinds(table: Table) -> list[str]:
    return list(
        {row["_row"]: row["row_kind"] for row in observations.observed(table).rows}.values()
    )


def test_a_groups_row_that_adds_up_its_parts_is_its_subtotal() -> None:
    table = _ethnic_table()
    table.subtotal_rows = set()
    assert _kinds(table) == ["subtotal", "data", "data", "total"]


@pytest.mark.parametrize("value", [99, None])
def test_a_groups_row_without_the_sum_of_its_parts_stays_data(value: int | None) -> None:
    table = _ethnic_table()
    table.subtotal_rows = set()
    cell = table.layout.rows[2].pop("E")
    if value is not None:
        # A part whose name the sheet leaves out keeps its value in every sum.
        table.layout.rows[2]["E"] = dataclasses.replace(cell, value=value, text=str(value))
    assert _kinds(table) == ["data", "data", "data", "total"]


def test_a_total_keeps_a_heading_of_its_own_and_no_other() -> None:
    rows = [
        ["All schools", None, None],
        [None, "Schools", 30],
        [None, "Pupils", 900],
        ["Primary", None, None],
        [None, "Schools", 20],
        [None, "Pupils", 500],
        [None, "Total", 520],
    ]
    found = laid(grid([["School type", "Measure", "Number"], *rows]), "AB")
    columns = [
        Column("A", "school", "School type", "category", "School type"),
        Column("B", "measure", "Measure", "category", "Measure"),
        Column("C", "number", "Number", "count", "Number"),
    ]
    table = Table(found, "Schools", "", columns, {}, {3, 4, 8}, set())
    assert [row["school"] for row in records(table)] == [
        "All schools",
        "All schools",
        "Primary",
        "Primary",
        None,
    ]


def _grouped(
    rows: list[list], parent: str = "A", groups: frozenset = frozenset({2})
) -> list[str | None]:
    found = laid(grid([["Group", "Part", "Pupils"], *rows]), "AB")
    columns = [
        Column("A", "name", "Group", "category", "Group"),
        Column("B", "part", "Part", "category", "Part", parent=parent),
        Column("C", "pupils", "Pupils", "count", "Pupils"),
    ]
    table = Table(found, "Pupils", "", columns, dict.fromkeys(groups, 1), set(), set())
    return [row["row_group"] for row in records(table)]


def test_a_group_holding_figures_ends_at_the_next_name_in_its_column() -> None:
    rows = [["Black", None, 40], [None, "Caribbean", 25], ["Black", "African", 15]]
    assert _grouped([*rows, ["Chinese", None, 8], ["Unknown", None, 2]]) == [
        *["Black"] * 3,
        None,
        None,
    ]


def test_a_group_keeps_the_parts_named_in_its_own_column() -> None:
    region = [["North East", None, 40], ["Darlington", "E06", 25], ["Durham", "E07", 15]]
    assert _grouped(region, parent="") == ["North East"] * 3


def test_a_heading_without_figures_keeps_every_row_below_it() -> None:
    rows = [["Sessions missed", None, None], ["Overall", None, 40], [None, "Illness", 25]]
    assert set(_grouped(rows)) == {"Sessions missed"}


def test_a_heading_in_its_rows_own_column_names_their_group_and_unit() -> None:
    rows = [
        ["Primary", None, None],
        [None, "Schools", 20],
        [None, "Sessions missed (%)", None],
        [None, "Overall", 15.2],
        [None, "Share of absence (%)", None],
        [None, "Overall", 28.5],
        ["Special", None, None],
        [None, "Schools", 5],
        [None, "All", 44],
    ]
    found = laid(grid([["School type", "Measure", "Number"], *rows]), "AB")
    columns = [
        Column("A", "school", "School type", "category", "School type"),
        Column("B", "measure", "Measure", "category", "Measure"),
        Column("C", "number", "Number", "mixed", "Number"),
    ]
    table = Table(found, "Schools", "", columns, {2: 1, 8: 1}, {10}, set())
    table.measures = {"schools": "count", "sessions missed": "percent"}
    read = [(row["school"], row["row_group"], row["row_unit"]) for row in records(table)]
    assert read == [
        ("Primary", "Primary", "count"),
        ("Primary", "Primary · Sessions missed (%)", "percent"),
        ("Primary", "Primary · Share of absence (%)", None),
        ("Special", "Special", "count"),
        (None, None, None),
    ]
    # A brief's rows state the group their labels leave out.
    listed = card(0, table)["listed_rows"]
    assert [row.get("group") for row in listed] == [
        None,
        "Primary · Sessions missed (%)",
        "Primary · Share of absence (%)",
        None,
        None,
    ]
    # A question names one group of a path, so each is a value of its own.
    assert "sessions missed" in store.row_labels(table)


def test_a_heading_ends_where_its_column_names_something_else() -> None:
    rows = [["Sessions missed", None, None], [None, "Overall", 35], ["Absentees", None, 18]]
    assert _grouped(rows, parent="", groups=frozenset()) == [None, None]


def test_a_heading_after_a_group_with_figures_starts_its_own_group() -> None:
    rows = [["Black", None, 40], ["Sessions missed", None, None], ["Overall", None, 40]]
    assert _grouped(rows, groups=frozenset({2, 3})) == ["Black", "Sessions missed"]


def test_a_table_of_one_period_keeps_its_rows_with_clean_labels() -> None:
    table = _ethnic_table()
    for column in table.columns:
        column.period = "2019" if column.kind == "value" else ""
    found = observations.observed(table)
    assert [(row["broad"], row["ethnicity"]) for row in found.rows] == [
        ("White", None),
        ("White", "British"),
        ("White", "Irish"),
        ("All pupils", None),
    ]
    assert found.columns is table.columns and found.letters == {}


async def test_a_query_over_periods_shows_and_cites_the_cell_of_each_period(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _ethnic_table()
    for cells in table.layout.rows.values():
        for cell in cells.values():
            cell.rendered = True
    document = {"_id": "doc", "filename": "Ethnicity.xlsx"}
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    session = queries.TableSession({"a1": (document, card(0, table))})
    sources: list[dict] = []
    try:
        sql = "SELECT period, absence_rate FROM a1 WHERE ethnicity = 'Irish' ORDER BY period"
        found = await session.query(sql, {}, sources)
    finally:
        await session.close()
    # Each period's text is its own, though both periods share a worksheet row.
    assert [(row[0], row[3]) for row in found["rows"]] == [("2018", "6.0"), ("2019", "6.5")]
    assert sources[0]["cells"] == ["C4", "D4"]


async def test_a_query_tells_a_mark_once_and_cites_cells_only_when_every_query_names_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _ethnic_table()
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    document = {"_id": "doc", "filename": "Ethnicity.xlsx"}
    session = queries.TableSession({"a1": (document, card(0, table))})
    sources: list[dict] = []
    rate = "SELECT absence_rate FROM a1 WHERE period = '2018' AND ethnicity = "
    joined = "WITH a AS (SELECT * FROM a1), b AS (SELECT * FROM a1) SELECT count(*) FROM a, b"
    notes, cells = [], []
    try:
        named = [f"{rate}'{name}'" for name in ("None", "Irish", "British", "None")]
        for sql in (*named, joined):
            reply = json.loads(await session.run_sql({"sql": sql}, {}, sources))
            notes.append("British: Includes Gypsy and Roma" in reply.get("note", ""))
            cells.append(sources[0]["cells"])
    finally:
        await session.close()
    assert notes == [False, False, True, False, False]
    assert "Notes: British: Includes Gypsy and Roma" in sources[0]["text"]
    # A query that found no row changes nothing, while a join names no cells for what it found.
    assert cells == [None, ["C4"], ["C4", "C3"], ["C4", "C3"], []]


async def test_a_query_over_several_tables_tells_the_source_of_each(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _ethnic_table()
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    document = {"_id": "doc", "filename": "Ethnicity.xlsx"}
    sheet = card(0, table)
    label = {"header": "", "unit": "", "period": "", "label": "", "type": "category"}
    passage = {
        "passage": 1,
        "columns": [{**label, "name": "ethnicity"}],
        "records": [{"_row": 1, "ethnicity": "Irish"}],
        "title": "",
        "worksheet": "",
    }
    offered = {
        "a1": (document, sheet),
        "a2": (document, {**sheet, "worksheet": "Other"}),
        "p1": ({"_id": "d", "filename": "a.pdf"}, passage),
    }
    session = queries.TableSession(offered)
    sources: list[dict] = [{"text": "Irish", "worksheet": None}]
    joined = "SELECT count(*) FROM a2 JOIN a1 USING (ethnicity) JOIN p1 USING (ethnicity)"
    try:
        reply = json.loads(await session.run_sql({"sql": joined}, {}, sources))
    finally:
        await session.close()
    told = {alias: sources[number - 1]["worksheet"] for alias, number in reply["sources"].items()}
    assert told == {"a1": sheet["worksheet"], "a2": "Other", "p1": None}
    assert len(sources) == 3


async def test_a_query_result_is_a_table_whose_cells_keep_the_signs_they_print(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _ethnic_table()
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    session = queries.TableSession({"a1": ({"_id": "d", "filename": "a.xlsx"}, card(0, table))})
    sources: list[dict] = []
    try:
        await session.run_sql({"sql": "SELECT '|Z| < 2' AS score, 'x' AS y FROM a1"}, {}, sources)
    finally:
        await session.close()
    assert "<tr><th>score</th><th>y</th>" in sources[0]["text"]
    assert "<tr><td>|Z| &lt; 2</td><td>x</td>" in sources[0]["text"]


def test_value_columns_over_periods_need_a_period_each_and_a_label_per_measure() -> None:
    def role(letter: str, label: str, period: str) -> structure.ColumnRole:
        return structure.ColumnRole(
            letter=letter,
            name=f"c_{letter.lower()}",
            type="percent",
            label=label,
            unit="",
            period=period,
            parent="",
        )

    missing = [role("C", "Rate", "2018"), role("D", "Rate", "2019"), role("E", "Pupils", "")]
    assert structure._period_fault(missing) == (
        "Columns E name no period while others do: give each its period."
    )
    repeated = [role("C", "Rate", "2018"), role("D", "Rate", "2018"), role("E", "Rate", "2019")]
    assert "Columns C and D hold one label" in structure._period_fault(repeated)
    assert structure._period_fault([role("C", "Rate", "2018"), role("D", "Pupils", "")]) is None
    dated = [role("C", "Rate 2018", "2018"), role("D", "Rate 2019", "2019")]
    assert "C, D name their period" in structure._period_fault(dated)
    # One column of another year, as a header's own slip gives it, makes no period of the rest.
    apart = _ethnic_table()
    apart.columns = [*apart.columns[:2], apart.columns[2], apart.columns[4]]
    assert observations.measures(apart) == {}
    table = _ethnic_table()
    table.columns[4].label = "Absence rate"
    table.columns[4].type = "percent"
    table.columns[4].period = "2018"
    assert observations.measures(table) == {}


@pytest.mark.parametrize(("years", "listed"), [(3, True), (51, False)])
def test_a_card_lists_the_years_of_a_column_of_years(years: int, listed: bool) -> None:
    rows = [[f"{1960 + n}/{(61 + n) % 100:02}", n] for n in range(years) for _ in range(2)]
    found = laid(grid([["Year", "Deaths"], *rows]))
    columns = [
        Column("A", "year", "Year", "period", "Year"),
        Column("B", "deaths", "Deaths", "count", "Deaths"),
    ]
    table = Table(found, "Deaths", "", columns, {}, set(), set())
    year, deaths = card(0, table)["columns"]
    expected = {"values": list(dict.fromkeys(row[0] for row in rows))} if listed else {}
    assert {k: v for k, v in year.items() if k == "values"} == expected
    assert "values" not in deaths


def test_a_card_states_parents_marks_and_each_measure_cell_by_period() -> None:
    found = card(0, _ethnic_table())
    columns = {column["name"]: column for column in found["columns"]}
    assert list(columns) == ["broad", "ethnicity", "period", "absence_rate", "pupils"]
    assert columns["ethnicity"]["parent"] == "A"
    assert columns["period"]["values"] == ["2018", "2019"]
    assert columns["absence_rate"]["letters"] == {"2018": "C", "2019": "D"}
    assert columns["pupils"]["letters"] == {"2019": "E"}
    assert found["marks"] == [
        {"text": "British (1)", "plain": "British", "note": "Includes Gypsy and Roma"}
    ]
    # A brief names each worksheet row once, whatever periods it spans.
    assert [row["labels"] for row in found["listed_rows"]] == [
        "White",
        "White · British",
        "White · Irish",
        "All pupils",
    ]


def _deaths(*extra: list) -> Table:
    rows = [
        [year, industry, kind, deaths]
        for year, falls in (("2018", 3), ("2019", 5))
        for industry, share in (("All industries", 3), ("Farming", 2), ("Mining", 1))
        for kind, deaths in (
            ("All kinds", share * (falls + 1)),
            ("Falls", share * falls),
            ("Fire", share),
        )
    ]
    header = ["Year", "Industry", "Kind", "Deaths"]
    columns = [
        Column("A", "year", "Year", "period", "Year"),
        Column("B", "industry", "Industry", "category", "Industry"),
        Column("C", "kind", "Kind", "category", "Kind"),
        Column("D", "deaths", "Deaths", "count", "Deaths"),
    ]
    found = laid(grid([header, *rows, *extra]), "ABC")
    return Table(found, "Deaths", "Deaths at work.", columns, {}, set(), set())


def test_the_label_whose_rows_add_up_the_others_is_found_in_each_column() -> None:
    found = observations.observed(_deaths())
    assert observations.totals(found) == {"industry": "All industries", "kind": "All kinds"}


def test_a_total_is_found_in_a_column_and_in_the_parent_that_names_it_too() -> None:
    codes = {"Every item": "A-B", "Pen": "A", "Book": "B"}
    values = [("Pen", 2, 1), ("Book", 3, 4), ("Every item", 5, 5)]
    columns = [
        Column("A", "code", "Code", "category", "Code"),
        Column("B", "item", "Item", "category", "Item", parent="A"),
        Column("C", "first", "First", "count", "First"),
        Column("D", "second", "Second", "count", "Second"),
    ]
    found = laid(
        grid([["Code", "Item", "First", "Second"], *([codes[v[0]], *v] for v in values)]), "AB"
    )
    table = Table(found, "Items", "", columns, {}, set(), set())
    assert observations.totals(observations.observed(table)) == {
        "code": "A-B",
        "item": "Every item",
    }


def test_a_label_that_misses_one_sum_is_no_total() -> None:
    table = _deaths(["2020", "All industries", "Falls", 9], ["2020", "Farming", "Falls", 4])
    assert "industry" in observations.totals(observations.observed(table))
    table = _deaths(
        ["2020", "All industries", "Falls", 9],
        ["2020", "Farming", "Falls", 4],
        ["2020", "Mining", "Falls", 4],
    )
    assert "industry" not in observations.totals(observations.observed(table))


def _amounts(rows: list[list]) -> dict[str, str]:
    columns = [
        Column("A", "item", "Item", "category", "Item"),
        Column("B", "first", "First", "count", "First"),
        Column("C", "second", "Second", "count", "Second"),
    ]
    found = laid(grid([["Item", "First", "Second"], *rows]))
    table = Table(found, "Items", "", columns, {}, set(), set())
    return observations.totals(observations.observed(table))


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([["Pen", 2, 1], ["Book", 3, 4], ["Every item", 5, 5]], {"item": "Every item"}),
        # One sum that fits, beside a column whose sum does not, can be a coincidence.
        ([["Pen", 2, 1], ["Book", 3, 4], ["Bag", 5, 9]], {}),
        # Two labels fit when the other parts are empty, so neither is known to be the total.
        ([["Pen", 5, 7], ["Book", 0, 0], ["Every item", 5, 7]], {}),
        ([["Pen", 0, 0], ["Book", 0, 0], ["Every item", 0, 0]], {}),
        ([["Pen", 5, 7], ["Every item", 5, 7]], {}),
    ],
)
def test_a_total_needs_two_sums_that_fit_one_label_alone(rows: list, expected: dict) -> None:
    assert _amounts(rows) == expected


def test_a_mixed_measure_over_periods_is_named_value() -> None:
    table = _ethnic_table()
    table.columns = table.columns[:4]
    for column in table.columns[2:]:
        column.type, column.label = "mixed", "Number of schools"
    assert list(observations.measures(table)) == ["value"]
