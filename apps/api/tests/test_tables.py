"""Spreadsheet tables: layout, confirmed structure, the stored database, the SQL sandbox and the
query loop, on the public absence workbook."""

import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from langchain_core.messages import AIMessage
from openpyxl.utils.cell import get_column_letter

from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import agent, compare, sandbox, structure
from knowledge_assistant.tables.layout import is_number, layout, reads_as_text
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
    """Table 9 as a confirmed structure would describe it: codes are labels, and each region
    row heads its local authorities and totals them."""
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
        # Group labels keep the sheet's footnote markers; the card lists them as written.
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
    added, error = await agent.enrich(state, [{"text": "passage"}])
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
    assert await agent.enrich(state, [{"text": "passage"}]) == ([{"text": "passage"}], None)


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
    added, error = await agent.enrich(state, [{"text": "passage"}])
    assert added == [{"text": "passage"}] and error.startswith("The spreadsheet tables")


def grid(rows: list[list[object]], name: str = "Sheet") -> spreadsheets.Sheet:
    """A sheet from values by row, starting at A1; None leaves a cell empty."""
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
        sources, all_failed = await agent._loop("Highest rate?", offered, workspace)
    finally:
        workspace.close()
    answers = [m for m in sent[-1] if m.type == "tool"]
    assert [m.tool_call_id for m in answers] == ["x", "y", "z"]
    assert all(m.content.startswith("Error:") for m in answers)
    assert sources == [] and all_failed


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
    assert await agent.enrich(state, []) == ([], agent.UNAVAILABLE)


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
        sources, all_failed = await agent._loop("How many?", offered, workspace)
    finally:
        workspace.close()
    # Five calls a turn: the second turn runs three, and the budget of eight ends the loop.
    assert len(turns) == 2 and len(sources) == agent.MAX_CALLS and not all_failed


def test_a_queried_worksheet_adds_its_context_to_search_and_not_its_rows(sheets: dict) -> None:
    table9 = sheets["Table 9"]
    passages = spreadsheets.chunks([table9, sheets["Table 1.1"]], {"Table 9"})
    queried = [p for p in passages if p["worksheet"] == "Table 9"]
    assert len(queried) == 1 and queried[0]["cell_range"] == table9.cell_range
    # Titles and footnotes are searchable; the authorities' rows are not.
    assert "Rows:" not in queried[0]["text"] and "2017/18" in queried[0]["text"]
    assert "Darlington" not in queried[0]["text"]
    assert len([p for p in passages if p["worksheet"] == "Table 1.1"]) >= 1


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
