"""What table data means: column types, row units, passage tables and typed query results."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from table_specs import role, table

from knowledge_assistant.clients.llm import REASKS, Refused
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.lineage import acting
from knowledge_assistant.tables import discovery, passages, queries, specify, structure
from knowledge_assistant.tables.store import card, workbook
from knowledge_assistant.usage.tracker import UsageTracker

WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)
UMC = (
    "<p>We sell and market mainly wafers.</p><table><thead><tr><th>Application</th>"
    "<th>2017 (%)</th><th>2018 (%)</th><th>2019 (%)</th></tr></thead><tbody>"
    + "".join(
        f"<tr><td>{name}</td>{''.join(f'<td>{value}</td>' for value in values)}</tr>"
        for name, *values in (
            ("Communication", "48.6", "45.2", "52.2"),
            ("Consumer", "29.4", "28.6", "26.4"),
            ("Computer", "13.1", "16.3", "13.6"),
            ("Others", "8.9", "9.9", "7.8"),
            ("Total", "100.0", "100.0", "100.0"),
        )
    )
    + "</tbody></table>"
)


def table_1_1(measures: list[structure.Measure]) -> structure.SheetSpec:
    years = ["2014/15", "2015/16", "2016/17", "2017/18", "2018/19"]
    columns = [
        role("B", "category", "School type"),
        role("C", "category", "Measure"),
        role("D", "category", "Absence type"),
        *[role(x, "mixed", "Value", period=y) for x, y in zip("EFGHI", years, strict=True)],
    ]
    found = table("B7:I52", columns, header_rows=[7, 8], measures=measures)
    return structure.SheetSpec(tables=[found], left_out=[])


MEASURES = [
    structure.Measure(text="Number of schools", type="count", unit=""),
    structure.Measure(text="Number of pupil enrolments (1)", type="count", unit=""),
    structure.Measure(text="Percentage of sessions missed due to (2):", type="percent", unit=""),
]


@pytest.fixture(scope="module")
def sheets() -> dict[str, spreadsheets.Sheet]:
    return {s.name: s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")}


def answering(monkeypatch: pytest.MonkeyPatch, *answers: structure.SheetSpec) -> AsyncMock:
    calls = AsyncMock(side_effect=list(answers))
    model = SimpleNamespace(ainvoke=calls)
    monkeypatch.setattr(
        specify,
        "chat_model",
        lambda _, **k: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    return calls


async def read_1_1(sheets: dict, monkeypatch: pytest.MonkeyPatch, *answers: object) -> tuple:
    calls = answering(monkeypatch, *answers)
    with acting("tables-run"):
        [found], _ = await specify.specify(sheets["Table 1.1"], "", UsageTracker())
    return found, calls


async def test_table_1_1_year_columns_are_mixed_and_every_row_carries_its_unit(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, _ = await read_1_1(sheets, monkeypatch, table_1_1(MEASURES))
    assert {c.type for c in table.columns if c.kind == "value"} == {"mixed"}
    units = {row["_row"]: row["row_unit"] for row in structure.records(table)}
    assert set(units.values()) == {"count", "percent"}
    assert units[12] == units[14] == "count" and units[50] == units[51] == "percent"
    found = card(0, table)
    period, value = found["columns"][3:]
    assert period["values"][0] == "2014/15" and value["type"] == "mixed"
    assert value["letters"]["2014/15"] == "E"
    listed = {row["_row"]: row for row in found["listed_rows"]}
    assert listed[28]["unit"] == "percent"
    assert "Percentage of sessions missed due to (2): · Overall absence" in listed[28]["labels"]


async def test_a_mixed_table_whose_measures_miss_rows_is_refused_with_its_worksheet_named(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(Refused, match="sit under no listed measure") as refused:
        # The same refused reading comes back to every ask, up to the bound.
        await read_1_1(sheets, monkeypatch, *[table_1_1(MEASURES[:1])] * (1 + REASKS))
    assert refused.value.reason == "The model couldn't read the tables of worksheet Table 1.1."


def test_the_umc_page_reads_as_five_rows_under_their_headers() -> None:
    [table] = passages.passage_tables(
        [{"text": UMC, "document_id": "d1", "filename": "UMC.pdf", "page_start": 1}]
    )
    columns = table["columns"]
    assert table["alias"] == "p1" and table["source"] == 1
    assert [(c.header, c.type, c.period) for c in columns[1:]] == [
        (f"{y} (%)", "measure", "") for y in ("2017", "2018", "2019")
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
    assert (columns[1].header, columns[1].type, columns[1].unit) == (
        "Pendapatan (Rp)",
        "measure",
        "",
    )
    assert passages.read(["A", "B"], [["x", "1,234.5"], ["y", "1.234,5"]]) is None
    assert passages.read(["Year", "Rate"], [["2006/7", "≈10.6"], ["2007/8", "≈10.4"]]) is None


def test_a_passage_tables_cell_that_writes_no_number_holds_none_beside_its_printed_text() -> None:
    texts = [["Leeds", "1,250,000"], ["York", "[x]"], ["Hull", "n/a"], ["Bath", "none"]]
    columns, rows = passages.read(["Area", "Pupils"], texts)
    # What a sign or word means is the answering model's to read from the printed text beside it.
    assert [r[columns[1].name] for r in rows] == [1250000.0, None, None, None]
    assert [r[f"{columns[1].name}_shown"] for r in rows] == ["1,250,000", "[x]", "n/a", "none"]
    # A code that writes digits but no number leaves its column words.
    assert passages.read(["Area", "Code"], [["Leeds", "1,250"], ["York", "A12"]]) is None


def test_a_passage_tables_values_are_told_apart_by_their_headers_alone() -> None:
    text = (
        "<table><tr><th>Dose</th><th># of patients</th><th>% of patients</th><th>Cost</th></tr>"
        "<tr><td>5 mg</td><td>12</td><td>40%</td><td>CHF 1,250.50</td></tr></table>"
    )
    [table] = passages.passage_tables([{"text": text, "document_id": "d1", "filename": "a.pdf"}])
    # What a value measures is read by the answering model from its header and printed cell.
    assert [(c.header, c.type) for c in table["columns"]][1:] == [
        ("# of patients", "measure"),
        ("% of patients", "measure"),
        ("Cost", "measure"),
    ]
    assert [table["rows"][0][c.name] for c in table["columns"][2:]] == [40, 1250.5]


def test_a_passage_table_keeps_the_signs_its_cells_print() -> None:
    rows = [
        "<tr><td><b>A | B</b></td><td>2*500 mg</td><td>1,234*</td><td>10</td></tr>",
        "<tr><td>FORM_12</td><td>&lt;5 mg</td><td><b>2,000,000</b></td><td>20</td></tr>",
    ]
    head = "<tr><th>Drug</th><th>Dose</th><th>Cost</th><th>Packs</th></tr>"
    text = "".join(["<p>Doses</p><table>", head, *rows, "</table>"])
    [table] = passages.passage_tables([{"text": text, "document_id": "d1", "filename": "a.pdf"}])
    first, second = table["rows"]
    assert [(r["drug"], r["dose"]) for r in (first, second)] == [
        ("A | B", "2*500 mg"),
        ("FORM_12", "<5 mg"),
    ]
    # A star after a figure marks it and is no digit of it, so the figure is read and shown with it.
    assert [(r["cost"], r["cost_shown"]) for r in (first, second)] == [
        (1234, "1,234*"),
        (2000000, "2,000,000"),
    ]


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
    assert len(sources) == 1 and found["sources"] == {"p1": 1} and found["mode"] == "stored"
    assert [c["role"] for c in found["columns"]] == ["row", "label", "value", "shown"]
    assert found["columns"][2]["type"] == "measure" and found["columns"][2]["period"] == ""
    assert [(c["type"], c["role"]) for c in summed["columns"]] == [
        ("measure", "value"),
        ("count", "value"),
    ]


async def test_a_mixed_columns_aggregate_and_an_expression_are_plain_measures(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, _ = await read_1_1(sheets, monkeypatch, table_1_1(MEASURES))
    offered = {"a1": ({"_id": "doc", "filename": "Absence.xlsx"}, card(0, table))}
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([table])))
    session = queries.TableSession(offered)
    try:
        found = await session.query(
            "SELECT absence_type_d, max(value) AS top, max(value) - min(value) AS spread "
            "FROM a1 WHERE row_unit = 'percent' AND period = '2018/19' GROUP BY 1",
            {},
            [],
        )
    finally:
        await session.close()
    kinds = {c["name"]: c["type"] for c in found["columns"]}
    # A mixed column's aggregate has no one unit, and an expression no column, so both are measures.
    assert kinds == {"absence_type_d": "category", "top": "measure", "spread": "measure"}


async def test_a_text_column_typed_as_a_measure_is_refused(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrong = table_1_1(MEASURES)
    wrong.tables[0].columns[1] = role("C", "measure", "Measure")
    with pytest.raises(Refused, match="no number and no mark the answer names"):
        await read_1_1(sheets, monkeypatch, *[wrong] * (1 + REASKS))


async def test_a_count_column_holding_fractions_is_refused(
    sheets: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrong = table_1_1(MEASURES)
    wrong.tables[0].columns[3] = role("E", "count", "Value", period="2014/15")
    with pytest.raises(Refused, match="E in rows 17, 18, 19"):
        await read_1_1(sheets, monkeypatch, *[wrong] * (1 + REASKS))


def test_the_specification_request_counts_a_block_combining_all_groups_as_totals() -> None:
    assert "Every row of a block whose heading combines" in specify.SPEC_SYSTEM


def test_a_passage_table_names_the_group_each_row_stands_in() -> None:
    text = (
        "<h2>Absence</h2><table><thead><tr><th>Reason</th><th>Rate (%)</th></tr></thead>"
        '<tbody><tr><th scope="rowgroup">Share of sessions</th></tr>'
        "<tr><td>Illness</td><td>52.6</td></tr></tbody>"
        '<tbody><tr><th scope="rowgroup">Rate of sessions</th></tr>'
        "<tr><td>Illness</td><td>2.5</td></tr></tbody></table>"
    )
    [table] = passages.passage_tables([{"text": text, "document_id": "d1", "filename": "a.pdf"}])
    assert table["title"] == "Absence"
    assert [(row["reason"], row["row_group"]) for row in table["rows"]] == [
        ("Illness", "Share of sessions"),
        ("Illness", "Rate of sessions"),
    ]


def test_a_passage_tables_column_takes_every_title_over_it() -> None:
    text = (
        "<table><caption>Pupils by year</caption>"
        '<tr><th rowspan="2">Area</th><th colspan="2">Pupils</th></tr>'
        "<tr><th>2024</th><th>2025</th></tr>"
        "<tr><td>Leeds</td><td>1,250,000</td><td>1,300,000</td></tr></table>"
    )
    [table] = passages.passage_tables([{"text": text, "document_id": "d1", "filename": "a.pdf"}])
    assert table["title"] == "Pupils by year"
    assert [column.header for column in table["columns"]] == [
        "Area",
        "Pupils / 2024",
        "Pupils / 2025",
    ]


def test_a_passage_tables_titles_are_the_header_cells_the_html_standard_gives_its_values() -> None:
    # A group's title row heads the rows under it until the next, so no column takes the first.
    text = (
        "<table><thead><tr><th>Indication</th><th>Dose (mg)</th></tr></thead><tbody>"
        '<tr><th colspan="2">Dicloxacillin</th></tr><tr><td>Adult</td><td>250</td></tr>'
        '<tr><th colspan="2">Doxycycline</th></tr><tr><td>Adult</td><td>100</td></tr>'
        "</tbody></table>"
    )
    [table] = passages.passage_tables([{"text": text, "document_id": "d1", "filename": "a.pdf"}])
    assert [column.header for column in table["columns"]] == ["Indication", "Dose (mg)"]
    assert [(row["indication"], row["row_group"]) for row in table["rows"]] == [
        ("Adult", "Dicloxacillin"),
        ("Adult", "Doxycycline"),
    ]
