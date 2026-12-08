"""Spreadsheet tables from layout to the query loop, on the public absence workbook."""

import asyncio
import io
import json
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import bson
import duckdb
import httpx
import pytest
from bson import ObjectId
from openpyxl import Workbook
from openpyxl.utils.cell import coordinate_from_string, get_column_letter
from openpyxl.worksheet.table import Table as ExcelTable

from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.documents.spreadsheets import is_number
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.tables import compare, discovery, queries, sandbox, store, structure
from knowledge_assistant.tables.layout import (
    CONTEXT_CHARS,
    context,
    heading,
    layout,
    position,
    promoted,
    search_inputs,
    text_rows,
)
from knowledge_assistant.tables.regions import regions as table_regions
from knowledge_assistant.tables.store import card, workbook
from knowledge_assistant.tables.structure import Column, Table, derived, records
from knowledge_assistant.visualizations import datasets

WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)


def searched(sheet: spreadsheets.Sheet) -> tuple[str, list[str], str, set[int]]:
    return search_inputs(layout(sheet))


@pytest.fixture(scope="module")
def sheets() -> dict[str, spreadsheets.Sheet]:
    return {s.name: s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")}


def regions(sheets: dict) -> Table:
    """Table 9 as a confirmed structure describes it, with region rows heading their authorities."""
    found = layout(sheets["Table 9"])
    columns = [
        Column(c.letter, c.name, c.header, "category" if c.letter == "C" else c.type, c.label)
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
        measures=[],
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


async def test_table_session_describes_and_runs_sql_into_cited_sources(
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
    monkeypatch.setattr(
        discovery,
        "documents",
        SimpleNamespace(
            find=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[document]))
        ),
    )
    monkeypatch.setattr(discovery, "embed_query", AsyncMock(return_value=[1.0]))
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Highest rate?")}
    briefs, offered, error = await discovery.discover(state)
    assert error is None and len(briefs) == 1 and "a1" in offered
    assert "tables" not in offered["a1"][0] and "embedding" not in offered["a1"][1]
    session = queries.TableSession(offered)
    results: dict = {}
    try:
        described, failed = session.describe({"alias": "a1"})
        assert not failed and "embedding" not in described and "LA Code" in described
        added: list[dict] = []
        bad_reply = await session.run_sql({"sql": "SELECT nope"}, results, added)
        assert bad_reply.startswith("Error:") and added == []
        reply = await session.run_sql(
            {"sql": f"SELECT max(\"{pct}\") AS top FROM a1 WHERE row_kind = 'data'"}, results, added
        )
        assert '"mode": "computed"' in reply and '"source": 1' in reply
        top = {"sql": f'SELECT "{pct}" FROM a1 ORDER BY 1 DESC LIMIT 3'}
        assert "LIMIT left rows out" in await session.run_sql(top, results, [])
        assert "LIMIT left rows out" not in reply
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
        assert nothing[0]["cells"] == []
    finally:
        await session.close()


async def test_a_filter_no_label_matches_names_the_labels_written_like_it() -> None:
    labels = [*(f"Council {n}" for n in range(150)), "2024/25r", "2025/26p", "Construction"]
    rows = [{"_row": n, "label": label, "deaths": n} for n, label in enumerate(labels, 1)]
    texts = {"header": "", "unit": "", "period": "", "label": ""}
    columns = [
        {**texts, "name": "label", "type": "category"},
        {**texts, "name": "deaths", "type": "count"},
    ]
    table = {"passage": 1, "columns": columns, "records": rows}
    session = queries.TableSession({"p1": ({"_id": "d", "filename": "a.pdf"}, table)})

    async def note(where: str) -> str:
        found = {"tables": ["p1"], "sql": f"SELECT deaths FROM p1 WHERE {where}"}
        return await session.other_spellings(found)

    try:
        assert (
            await note("label = '2024/25'") == "no row is labelled '2024/25', but '2024/25r' exist"
        )
        assert "'Construction'" in await note("label = 'construction'")
        for matched in (
            "label ILIKE '%2025/26%'",
            "label = 'Council 149' AND row_kind = 'data'",
            "label = 'Something else entirely'",
        ):
            assert await note(matched) == ""
    finally:
        await session.close()


async def test_no_spreadsheet_in_scope_returns_empty_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        discovery,
        "documents",
        SimpleNamespace(find=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[]))),
    )
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Who approves?")}
    assert await discovery.discover(state) == ([], {}, None)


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
    found = layout(sheet)
    columns = [
        Column(c.letter, c.name, c.header, "category" if c.letter == "C" else c.type, c.label)
        for c in derived(found)
    ]
    table = Table(found, "", "", columns, set(), set(), set())
    workspace = sandbox.Workspace({"a1": sandbox.Source(workbook([table]), "t0")})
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
            structure.ColumnRole(
                letter="A", name="region", type="category", label="Region", unit="", period=""
            ),
            structure.ColumnRole(
                letter="B", name="sales_2019", type="count", label="Sales", unit="", period="2019"
            ),
            structure.ColumnRole(
                letter="C", name="sales_2020", type="count", label="Sales", unit="", period="2020"
            ),
        ],
        header_rows=[1],
        group_rows=[],
        total_rows=[],
        subtotal_rows=[],
        measures=[],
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
    finally:
        await session.close()
    assert "projection" not in r1 and "projection" not in r2
    # Both queries read one worksheet, so they share its one source.
    assert len(sources) == 1 and "row_group, count(*)" in sources[0]["text"]
    stored_res, comp_res = results.values()
    assert stored_res["mode"] == "stored" and comp_res["mode"] == "computed"
    # Companion displayed-text column is auto-attached for projected value columns.
    assert [(c["name"], c["role"], c["letter"]) for c in stored_res["columns"]] == [
        ("area", "label", "D"),
        (names["AE"], "value", "AE"),
        ("_row", "row", None),
        (f"{names['AE']}_shown", "shown", "AE"),
    ]
    assert stored_res["limit"] == 2
    assert set(stored_res["row_meta"]) == {str(r[2]) for r in stored_res["rows"]}
    assert [(c["name"], c["role"], c["type"]) for c in comp_res["columns"]] == [
        ("row_group", "label", "category"),
        ("n", "value", "count"),
    ]


def test_a_queried_worksheet_adds_its_context_to_search_and_not_its_rows(sheets: dict) -> None:
    queried = ("Table 9", "Table 3.1")
    contexts = {(name, ""): searched(sheets[name]) for name in queried}
    chosen = [sheets[name] for name in ("Table 9", "Table 3.1", "Index")]
    passages = spreadsheets.chunks(chosen, contexts)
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
    assert not rows & set(layout(sheets["Table 9"]).rows)
    assert all("cells" not in p for p in passages if p["kind"] != "table")


async def test_a_question_naming_a_row_offers_its_table_first(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table9, table1 = card(0, regions(sheets)), card(1, regions(sheets))
    table1 |= {"worksheet": "Table 1.1", "title": "Absence by school type", "values": []}
    document = {"_id": ObjectId(), "filename": "Absence.xlsx"}
    found = [
        {**document, "tables": [{**table1, "embedding": [1.0]}, {**table9, "embedding": [0.1]}]}
    ]
    monkeypatch.setattr(discovery, "embed_query", AsyncMock(return_value=[1.0]))
    chosen = await discovery.candidates("What are Darlington's persistent absentees?", found)
    assert [c["worksheet"] for _, c in chosen] == ["Table 9", "Table 1.1"]
    assert "darlington" in table9["values"] and "north east" in table9["values"]
    assert not discovery.mentions("What about Darlingtonshire?", table9["values"])


async def test_a_table_counts_when_named_or_judged_to_hold_the_answer_not_for_a_row_named(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table9, close = card(0, regions(sheets)), card(1, regions(sheets))
    close |= {"worksheet": "Table 1.1", "title": "Absence by school type", "values": []}
    document = {"_id": ObjectId(), "filename": "Absence.xlsx"}
    found = [
        {**document, "tables": [{**close, "embedding": [1.0]}, {**table9, "embedding": [0.1]}]}
    ]
    monkeypatch.setattr(discovery, "embed_query", AsyncMock(return_value=[1.0]))
    monkeypatch.setattr(discovery, "chances", AsyncMock(return_value=[0.02, 0.02]))
    # A row's name in a question about duties is no reason to offer the table of its figures.
    assert await discovery.candidates("What must schools in Darlington do?", found) == []
    chosen = await discovery.candidates("What does Table 9 say about Darlington?", found)
    assert [c["worksheet"] for _, c in chosen] == ["Table 9"]
    monkeypatch.setattr(discovery, "chances", AsyncMock(side_effect=httpx.ConnectError("down")))
    with pytest.raises(httpx.ConnectError):
        await discovery.candidates("What must schools do?", found)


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


def test_labels_rewritten_as_text_are_reported_as_replaced_rows() -> None:
    numbers = grid([["Rule", "Limit"], ["Taxi", 150], ["Hotel", 900]], "Rules")
    taxi = "Taxi, allowed after nine in the evening or when carrying equipment"
    words = grid([["Rule", "Limit"], [taxi, 150], ["Hotel", 900]], "Rules")
    found = {(c["kind"], c["summary"]) for c in compare.changes([numbers], [words])}
    assert found == {("removed", "Rules · Taxi"), ("added", f"Rules · {taxi}")}


async def test_table_changes_need_both_originals() -> None:
    previous = {"_id": ObjectId(), "source_format": "xlsx", "original_available": False}
    document = {"_id": ObjectId(), "source_format": "xlsx", "original_available": True}
    assert await compare.table_changes(previous, document) == []


def test_label_values_keep_sheet_order_and_match_at_any_length() -> None:
    long = "State funded primary secondary and special schools"
    rows = [["Area", "Pupils"], ["Zeta (2019)", 1], [long, 2], ["Total", 3], ["Alpha", 4]]
    found = layout(grid(rows))
    values = card(0, Table(found, "", "", derived(found), set(), set(), set()))["values"]
    assert values == ["zeta 2019", long.lower(), "total", "alpha"]
    assert discovery.mentions(f"What about {long.lower()} in 2019?", values)
    assert not discovery.mentions("What about Alphaville?", values)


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
    data = workbook([table])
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
        spreadsheets.chunks([sheet], {("Counts", ""): searched(sheet)})[0]["text"]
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
    found = layout(sheets["Table 5.4"])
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


INDUSTRIES = [f"Manufacture of food, drink and tobacco products, group {n}" for n in range(4)]


@pytest.mark.parametrize("years", [1, 2, 3])
def test_long_names_are_searched_once_however_often_they_repeat(years: int) -> None:
    rows = [["Year", "Industry", "Injuries"]]
    rows += [[2020 + y, name, y + n] for y in range(years) for n, name in enumerate(INDUSTRIES)]
    sheet = grid(rows, "Injuries")
    passages = spreadsheets.chunks([sheet], {("Injuries", ""): searched(sheet)})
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
    found = layout(sheet)
    assert text_rows(found) == {2, 5, 10}
    passages = spreadsheets.chunks([sheet], {("Register", ""): searched(sheet)})
    assert [p["cell_range"] for p in passages[1:]] == ["A2:C2", "A5:C5", "A10:C10"]
    assert all(p["text"].startswith(heading(found)) for p in passages[1:])


def test_worksheet_text_and_table_contexts_are_extracted_but_table_rows_are_not() -> None:
    notes = grid([["Notes"], ["Figures for 2025/26 are provisional and revised next year."]])
    numbers = grid([["", ""], [1, 2], [3, 4]], "Numbers")
    table = grid([["Area", "Pupils"], ["Leeds", 5], ["York", 3]], "Counts")
    passages = spreadsheets.chunks([notes, numbers, table], {("Counts", ""): searched(table)})
    assert [(p["worksheet"], p["kind"]) for p in passages] == [
        ("Sheet", "text"),
        ("Numbers", "rows"),
        ("Counts", "table"),
    ]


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
    contexts = {("Report", part.region): searched(part) for part in parts}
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
    assert queries._readable(value, places) == read


def test_a_query_lists_the_sheet_rows_it_read_beside_each_result_or_in_all() -> None:
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE a1 AS SELECT * FROM (VALUES (8, 'Construction', 18), (9, 'Construction', 50),"
        " (10, 'Farming', 23)) t(_row, industry, deaths)"
    )

    def read(sql: str, each: bool) -> list[tuple] | None:
        tree = json.loads(connection.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
        found = sandbox.reading(tree, each)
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
    assert queries._spelled(value, {"role": "value", "places": places}, places) == written


def test_a_mixed_column_writes_each_value_at_its_own_decimals() -> None:
    column = {"name": "value", "role": "value", "places": 1, "type": "mixed"}
    names = ["value", "value_shown"]
    for value, shown, written in [(21214.0, "21,214", "21,214"), (5.4899, "5.5", "5.5")]:
        places = queries.cell_places(column, [value, shown], names)
        assert queries._spelled(value, column, places) == written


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
    pairs = {"a1": ({"filename": "absence.xlsx"}, found_card)}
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
    }
    found = queries.computed(pairs, "SELECT ...", result, {})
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
