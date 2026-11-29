import json
from pathlib import Path

import pytest
from bson import ObjectId

from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import agent, passages, sandbox, store, structure
from knowledge_assistant.tables.layout import layout

WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)
UMC = """| Application | 2017 | 2018 | 2019 |
| --- | ---: | ---: | ---: |
| | % | % | % |
| Communication | 48.6 | 45.2 | 52.2 |
| Consumer | 29.4 | 28.6 | 26.4 |
| Computer | 13.1 | 16.3 | 13.6 |
| Others | 8.9 | 9.9 | 7.8 |
| Total | 100.0 | 100.0 | 100.0 |"""


@pytest.fixture(scope="module")
def absence_table() -> structure.Table:
    sheet = next(
        s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx") if s.name == "Table 1.1"
    )
    return structure._fallback(layout(sheet))


def test_workbook_types_follow_row_units_from_headings(absence_table: structure.Table) -> None:
    card = store.card(0, absence_table)
    years = [column for column in card["columns"] if column["letter"] in "EFGHI"]
    assert [column["type"] for column in years] == ["mixed"] * 5
    assert [column["period"] for column in years] == [
        f"201{year}/{year + 11}" for year in range(4, 9)
    ]
    records = {record["_row"]: record for record in structure.records(absence_table)}
    assert records[14]["row_unit"] == "count"
    assert {records[row]["row_unit"] for row in (17, 18, 28, 39, 50, 51, 52)} == {"percent"}
    assert {record["row_unit"] for record in records.values()} == {"count", "percent"}


@pytest.mark.parametrize("mistaken", ["count", "period"])
def test_workbook_row_units_correct_a_homogeneous_type_from_the_model(mistaken: str) -> None:
    sheet = next(
        s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx") if s.name == "Table 1.2"
    )
    found = layout(sheet)
    model = structure.Structure(
        title="Persistent absence",
        description="",
        header_rows=[],
        group_rows=[],
        total_rows=[],
        subtotal_rows=[],
        columns=[
            structure.ColumnRole(
                letter=col.letter,
                name=col.name,
                label=col.label,
                type=mistaken if col.kind == "value" else "category",
            )
            for col in structure.derived(found)
        ],
        row_units=[structure.RowUnit(row=row, type="count") for row in found.rows],
    )
    columns, units = structure._checked(model, found)
    assert [column.type for column in columns if column.period] == ["mixed"] * 5
    assert units[14] == "count" and units[19] == "percent"


async def test_passage_tables_share_the_query_session_and_cite_the_page() -> None:
    source = {
        "document_id": str(ObjectId()),
        "filename": "UMC annual report 2019 - page 24.pdf",
        "chunk_id": "chunk",
        "page_start": 1,
        "page_end": 1,
        "text": UMC,
    }
    offered = passages.offered([source])
    assert list(offered) == ["p1"]
    doc, card = offered["p1"]
    years = [column for column in card["columns"] if column["type"] == "percent"]
    assert [column["period"] for column in years] == ["2017", "2018", "2019"]
    assert agent.brief("p1", doc, card, include_labels=True)["row_labels"][0] == "Communication"
    session = agent.TableSession(offered)
    results = {}
    try:
        latest = years[-1]["name"]
        reply, cited, failed = await session.run_sql(
            {"sql": f"SELECT _row, application, {latest} FROM p1 WHERE row_kind = 'data'"},
            results,
            2,
        )
    finally:
        await session.close()
    assert not failed and json.loads(reply)["source"] == 2
    assert cited[0]["chunk_id"] == "chunk" and not cited[0].get("worksheet")
    found = next(iter(results.values()))
    assert found["rows"][0][:3] == [1, "Communication", 52.2]
    assert found["columns"][2]["type"] == "percent"
    assert found["columns"][2]["letter"] is None
    assert len(found["rows"]) == 4


def test_passage_separators_must_be_consistent_for_numeric_types() -> None:
    table = """| Item | Amount (IDR) | Mixed syntax | Text |
| --- | --- | --- | --- |
| A | 1.234,5 | 2,500.25 | 5 |
| B | (1.450,2) | 2.500,30 | unknown |
| C | — | 2000 | - |"""
    _, found = passages.offered([{"filename": "Report.pdf", "page_start": 1, "text": table}])["p1"]
    assert [column["type"] for column in found["columns"]] == ["category", "amount", "text", "text"]
    rows = found["records"]
    assert [row["amount_idr"] for row in rows] == [1234.5, -1450.2, None]
    assert rows[0]["amount_idr_shown"] == "1.234,5"
    assert not passages.offered([{"filename": "Report.pdf", "text": table + "\n| incomplete |"}])


def test_computed_types_follow_expressions_not_output_names(absence_table: structure.Table) -> None:
    card = store.card(0, absence_table)
    year = next(column["name"] for column in card["columns"] if column["letter"] == "I")
    workspace = sandbox.Workspace({"a1": sandbox.Source(store.database([absence_table]), "t0")})
    try:
        sql = (
            f"SELECT COUNT(*) AS n, AVG({year}) AS mean_rate, 3 AS {year} "
            "FROM a1 WHERE row_unit = 'percent'"
        )
        found = agent.computed([({"filename": "Absence.xlsx"}, card)], sql, workspace.run(sql))
    finally:
        workspace.close()
    assert [column["type"] for column in found["columns"]] == ["count", "mixed", "measure"]
    assert [column["letter"] for column in found["columns"]] == [None, None, None]
