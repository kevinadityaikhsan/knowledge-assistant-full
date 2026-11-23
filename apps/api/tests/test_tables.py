"""Spreadsheet tables: layout, confirmed structure, the stored database, the SQL sandbox and the
query loop, on the public absence workbook."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from langchain_core.messages import AIMessage

from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import agent, sandbox, structure
from knowledge_assistant.tables.layout import layout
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
        title="Table 6", description="", columns=[], group_rows=[], total_rows=[], subtotal_rows=[]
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
    monkeypatch.setattr(agent.storage, "get_tables", AsyncMock(return_value=database([table])))
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Highest rate?")}
    added, error = await agent.enrich(state, [{"text": "passage"}])
    assert error is None
    assert "embedding" not in seen[1].content and "LA Code" in seen[1].content
    assert seen[2].content.startswith("Error:")
    assert [s.get("worksheet") for s in added] == ["Table 9", None]
    assert added[0]["cell_range"] == table.layout.cell_range and "16.07" in added[0]["text"]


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
    monkeypatch.setattr(agent.storage, "get_tables", AsyncMock(return_value=b"not a database"))
    monkeypatch.setattr(agent, "chat_model", lambda _: pytest.fail("No model call expected"))
    state = {"space_ids": ["school"], "analysis": SimpleNamespace(question="Highest rate?")}
    added, error = await agent.enrich(state, [{"text": "passage"}])
    assert added == [{"text": "passage"}] and error.startswith("The spreadsheet tables")
