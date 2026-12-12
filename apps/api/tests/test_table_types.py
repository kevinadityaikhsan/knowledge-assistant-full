"""What table data means: column types, row units, passage tables and typed query results."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import discovery, passages, queries, structure
from knowledge_assistant.tables.layout import layout
from knowledge_assistant.tables.store import card, workbook

WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)
UMC = """We sell and market mainly wafers.

| Application | 2017 (%) | 2018 (%) | 2019 (%) |
|---|---:|---:|---:|
| Communication | 48.6 | 45.2 | 52.2 |
| Consumer | 29.4 | 28.6 | 26.4 |
| Computer | 13.1 | 16.3 | 13.6 |
| Others | 8.9 | 9.9 | 7.8 |
| Total | 100.0 | 100.0 | 100.0 |"""


def role(letter: str, name: str, kind: str, label: str, period: str = "") -> structure.ColumnRole:
    return structure.ColumnRole(
        letter=letter, name=name, type=kind, label=label, unit="", period=period, parent=""
    )


def table_1_1(measures: list[structure.Measure]) -> structure.Structure:
    years = ["2014/15", "2015/16", "2016/17", "2017/18", "2018/19"]
    return structure.Structure(
        title="Pupil absence by type of school",
        description="",
        columns=[
            role("B", "school_type", "category", "School type"),
            role("C", "measure", "category", "Measure"),
            role("D", "absence_type", "category", "Absence type"),
            *[
                role(letter, f"value_{year.replace('/', '_')}", "mixed", "Value", year)
                for letter, year in zip("EFGHI", years, strict=True)
            ],
        ],
        header_row_count=0,
        group_rows=[],
        total_rows=[],
        subtotal_rows=[],
        measures=measures,
        marks=[],
    )


MEASURES = [
    structure.Measure(text="Number of schools", type="count", unit=""),
    structure.Measure(text="Number of pupil enrolments (1)", type="count", unit=""),
    structure.Measure(text="Percentage of sessions missed due to (2):", type="percent", unit=""),
]


@pytest.fixture(scope="module")
def sheets() -> dict[str, spreadsheets.Sheet]:
    return {s.name: s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")}


def confirming(monkeypatch: pytest.MonkeyPatch, *answers: structure.Structure) -> AsyncMock:
    calls = AsyncMock(side_effect=list(answers))
    model = SimpleNamespace(ainvoke=calls)
    monkeypatch.setattr(
        structure,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    return calls


async def test_table_1_1_year_columns_are_mixed_and_every_row_carries_its_unit(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirming(monkeypatch, table_1_1(MEASURES))
    table = await structure.confirm(layout(sheets["Table 1.1"]), "", None)
    assert {c.type for c in table.columns if c.kind == "value"} == {"mixed"}
    units = {row["_row"]: row["row_unit"] for row in structure.records(table)}
    assert set(units.values()) == {"count", "percent"}
    assert units[12] == units[14] == "count" and units[50] == units[51] == "percent"
    found = card(0, table)
    period, value = found["columns"][3:]
    assert period["values"][0] == "2014/15" and value["type"] == "mixed"
    assert value["letters"]["2014/15"] == "E"
    listed = {row["_row"]: row for row in found["listed_rows"]}
    assert listed[17]["unit"] == "percent"
    assert "Percentage of sessions missed due to (2): · Overall absence" in listed[17]["labels"]


async def test_a_mixed_table_whose_measures_miss_rows_gets_one_correction(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = confirming(monkeypatch, table_1_1(MEASURES[:1]), table_1_1(MEASURES))
    table = await structure.confirm(layout(sheets["Table 1.1"]), "", None)
    assert calls.await_count == 2
    assert "sit under no listed measure" in calls.await_args_list[1].args[0][1][1]
    assert all(r["row_unit"] for r in structure.records(table))


async def test_a_correction_that_still_misses_measures_keeps_the_structure(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirming(monkeypatch, table_1_1([]), table_1_1(MEASURES[2:]))
    table = await structure.confirm(layout(sheets["Table 1.1"]), "", None)
    units = {row["_row"]: row["row_unit"] for row in structure.records(table)}
    assert table.columns[0].name == "school_type"
    assert units[50] == "percent" and units[12] is None


def test_the_umc_page_reads_as_five_rows_in_percent() -> None:
    [table] = passages.passage_tables(
        [{"text": UMC, "document_id": "d1", "filename": "UMC.pdf", "page_start": 1}]
    )
    columns = table["columns"]
    assert table["alias"] == "p1" and table["source"] == 1
    assert [(c.type, c.period) for c in columns[1:]] == [
        ("percent", y) for y in ("2017", "2018", "2019")
    ]
    assert [r["row_kind"] for r in table["rows"]] == ["data"] * 5
    assert table["rows"][0][columns[3].name] == 52.2
    assert table["rows"][0][f"{columns[3].name}_shown"] == "52.2"


def test_indonesian_separators_read_and_a_mixed_table_stays_text() -> None:
    columns, rows = passages.read(
        ["Wilayah", "Pendapatan (Rp)"],
        [["Jawa", "1.234,5"], ["Bali", "(2.000,0)"], ["Jumlah", "-"]],
    )
    name = columns[1].name
    assert [r[name] for r in rows] == [1234.5, -2000.0, None]
    assert columns[1].type == "amount"
    assert passages.read(["A", "B"], [["x", "1,234.5"], ["y", "1.234,5"]]) is None
    assert passages.read(["Year", "Rate"], [["2006/7", "≈10.6"], ["2007/8", "≈10.4"]]) is None


def test_a_passage_table_reads_a_mark_as_a_missing_value_and_a_word_as_text() -> None:
    columns, rows = passages.read(
        ["Area", "Pupils"], [["Leeds", "1,250"], ["York", "[x]"], ["Hull", "n/a"]]
    )
    assert [r[columns[1].name] for r in rows] == [1250.0, None, None]
    assert passages.read(["Area", "Pupils"], [["Leeds", "1,250"], ["York", "none"]]) is None


async def test_a_query_over_a_passage_table_cites_the_passage_and_adds_no_source() -> None:
    sources = [{"text": UMC, "document_id": "d1", "filename": "UMC.pdf", "page_start": 1}]
    briefs, offered = discovery.with_passages([], {}, sources)
    assert briefs[0]["alias"] == "p1" and briefs[0]["source"] == 1 and briefs[0]["listed_rows"]
    session = queries.TableSession(offered)
    results: dict = {}
    try:
        found = await session.query(
            "SELECT _row, application, c_2019 FROM p1 WHERE row_kind = 'data'", results, sources
        )
        summed = await session.query(
            "SELECT sum(c_2019) AS s, count(*) AS n FROM p1", results, sources
        )
    finally:
        await session.close()
    assert len(sources) == 1 and found["source"] == 1 and found["mode"] == "stored"
    assert [c["role"] for c in found["columns"]] == ["row", "label", "value", "shown"]
    assert found["columns"][2]["type"] == "percent" and found["columns"][2]["period"] == "2019"
    assert [(c["type"], c["role"]) for c in summed["columns"]] == [
        ("percent", "value"),
        ("count", "value"),
    ]


async def test_a_mixed_columns_aggregate_and_an_expression_are_plain_measures(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirming(monkeypatch, table_1_1(MEASURES))
    table = await structure.confirm(layout(sheets["Table 1.1"]), "", None)
    offered = {"a1": ({"_id": "doc", "filename": "Absence.xlsx"}, card(0, table))}
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    session = queries.TableSession(offered)
    try:
        found = await session.query(
            "SELECT absence_type, max(value) AS top, max(value) - min(value) AS spread "
            "FROM a1 WHERE row_unit = 'percent' AND period = '2018/19' GROUP BY 1",
            {},
            [],
        )
    finally:
        await session.close()
    kinds = {c["name"]: c["type"] for c in found["columns"]}
    # A mixed column's aggregate has no one unit, and an expression no column, so both are measures.
    assert kinds == {"absence_type": "category", "top": "measure", "spread": "measure"}


async def test_a_text_column_typed_as_a_measure_gets_one_correction(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrong = table_1_1(MEASURES)
    wrong.columns[1] = role("C", "measure", "mixed", "Measure")
    calls = confirming(monkeypatch, wrong, table_1_1(MEASURES))
    table = await structure.confirm(layout(sheets["Table 1.1"]), "", None)
    assert "Columns C hold text" in calls.await_args_list[1].args[0][1][1]
    assert table.columns[1].kind == "label"
    calls = confirming(monkeypatch, wrong, wrong)
    kept = await structure.confirm(layout(sheets["Table 1.1"]), "", None)
    assert kept.columns[1].type == "category" and kept.columns[0].name == "school_type"


async def test_a_count_column_holding_fractions_gets_one_correction(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrong = table_1_1(MEASURES)
    wrong.columns[3] = role("E", "value_2014_15", "count", "2014/15", "2014/15")
    calls = confirming(monkeypatch, wrong, wrong)
    table = await structure.confirm(layout(sheets["Table 1.1"]), "", None)
    assert "E in rows 17, 18, 19" in calls.await_args_list[1].args[0][1][1]
    assert table.columns[3].type == "measure"


def test_the_structure_request_counts_a_block_combining_all_groups_as_total_rows() -> None:
    assert "every row of a block that combines all the table's groups" in structure.STRUCTURE_SYSTEM
