"""Every number's way from its source to the exact value queries use and the text readers see."""

import io
import json

import duckdb
import openpyxl
import pytest
from table_specs import plain_table

from knowledge_assistant.chat.prompts import DECIMAL_COMMA, format_sources
from knowledge_assistant.documents import notation, number_formats, spreadsheets
from knowledge_assistant.tables import passages, sandbox, store, structure
from knowledge_assistant.visualizations import datasets


def _column(sheet: spreadsheets.Sheet) -> tuple[list, list, int | None]:
    """The second column's stored values, displayed texts and decimals."""
    table = plain_table(sheet)
    rows, name = structure.records(table), table.columns[1].name
    shown = store.card(0, table)["columns"][1]["places"]
    return [row[name] for row in rows], [row[f"{name}_shown"] for row in rows], shown


def _workbook(values: list, number_format: str | None) -> spreadsheets.Sheet:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Branch", "Figure"])
    for name, value in zip("ABC", values, strict=True):
        sheet.append([name, value])
        if number_format:
            sheet.cell(sheet.max_row, 2).number_format = number_format
    data = io.BytesIO()
    book.save(data)
    return spreadsheets.read(data.getvalue(), "xlsx")[0]


@pytest.mark.parametrize(
    ("values", "number_format", "stored", "shown", "places"),
    [
        ([0.1607125, 0.05, 0.3], "0.0%", [16.07125, 5, 30], ["16.1%", "5.0%", "30.0%"], 1),
        ([1234567.5, 98.25, 5], "[$Rp-421]#,##0.00", [1234567.5, 98.25, 5], None, 2),
        # A header names the millions that a scaled format leaves out, and a letter names its own.
        ([1500000, 2750000, 900000], "0.0,,", [1.5, 2.75, 0.9], ["1.5", "2.8", "0.9"], 1),
        ([1500000, 2750000, 900000], '0.0,,"M"', [1500000, 2750000, 900000], None, 1),
        ([0.1234, 1.0832, 16.07125], None, [0.1234, 1.0832, 16.07125], None, None),
        (["1.250.000", "98.765", "1.500"], None, [1250000, 98765, 1500], None, None),
        (["12,5", "7,25", "30"], None, [12.5, 7.25, 30], ["12,5", "7,25", "30"], None),
    ],
)
def test_a_worksheet_column_holds_exact_values_on_the_scale_it_shows(
    values: list, number_format: str | None, stored: list, shown: list | None, places: int | None
) -> None:
    found = _column(_workbook(values, number_format))
    assert (found[0], found[2]) == (stored, places)
    assert shown is None or found[1] == shown


@pytest.mark.parametrize(
    ("text", "stored"),
    [
        ("Dept;Budget\nA;1.250.000,50\nB;840.000,00\nC;2.100\n", [1250000.5, 840000, 2100]),
        ('Dept,Budget\nA,"1,250,000.50"\nB,"840,000"\nC,"2,100"\n', [1250000.5, 840000, 2100]),
        ("Dept,Budget\nA,0.1234\nB,1.0832\nC,12.5\n", [0.1234, 1.0832, 12.5]),
    ],
)
def test_a_csv_column_is_read_in_the_notation_its_file_proves(text: str, stored: list) -> None:
    assert _column(spreadsheets.read(text.encode(), "csv")[0])[0] == stored


def test_codes_and_open_notations_are_never_turned_into_numbers() -> None:
    rows = spreadsheets.read(b"Code;Lot\n007;LOT 12\n1.250;PO 340\n", "csv")[0].rows
    assert [cell.value for row in rows[1:] for cell in row] == ["007", "LOT 12", "1.250", "PO 340"]


@pytest.mark.parametrize(
    ("cells", "around", "stored"),
    [
        (["1.250", "3.400"], "", None),
        (["1.250", "3.400"], "Total anggaran Rp 4.650.000", [1250, 3400]),
        (["1.250", "0.125"], "", [1.25, 0.125]),
        (["1,250", "3,400"], "", None),
        (["1,250", "3,400"], "Total 4,650,000", [1250, 3400]),
        (["(1,250)", "-3,400"], "Net of 1,000,000", [-1250, -3400]),
        (["12,5%", "7,25%"], "", [12.5, 7.25]),
        (["0.1234", "1.0832"], "", [0.1234, 1.0832]),
        (["1,234*", "2,000"], "Of 12,500,000 in all", [1234, 2000]),
        (["10⁹", "12"], "", None),
    ],
)
def test_a_printed_table_is_read_only_in_a_notation_its_document_proves(
    cells: list[str], around: str, stored: list[float] | None
) -> None:
    found = passages.read(["Dept", "Figure"], [["A", cells[0]], ["B", cells[1]]], around)
    assert (found and [row["figure"] for row in found[1]]) == stored


@pytest.mark.parametrize(
    ("text", "value", "english"),
    [
        ("11,819", 11819, "11,819"),
        ("Rp1.234,50", 1234.5, "Rp1,234.50"),
        ("1.250", 1.25, "1.250"),
        ("1.250", 1250, "1,250"),
        ("2.5M", 2500000, "2.5M"),
    ],
)
def test_a_displayed_text_is_told_apart_by_its_value(text: str, value: float, english: str) -> None:
    assert notation.in_english(text, value) == english


@pytest.mark.parametrize(
    ("value", "places", "english"),
    [
        (1.0901, None, "1.0901"),
        (1250, None, "1250"),
        (60499999.5, None, "60,499,999.5"),
        (-0.25, None, "-0.25"),
        (4.0, 1, "4.0"),
        (12500.0, 2, "12,500.00"),
    ],
)
def test_a_query_result_reaches_the_model_in_english_notation(
    value: float, places: int | None, english: str
) -> None:
    assert notation.spelled(value, places) == english


@pytest.mark.parametrize(
    ("expression", "kept"),
    [
        (
            "max(CASE WHEN p = 'b' THEN CAST(v AS DOUBLE) END) - max(CASE WHEN p = 'a' THEN v END)",
            True,
        ),
        ("sum(v) + 1", True),
        ("max(v) / min(v)", False),
        ("round(v, 2)", False),
    ],
)
def test_a_sum_or_difference_of_cells_keeps_their_decimals_and_a_ratio_does_not(
    expression: str, kept: bool
) -> None:
    sql = f"SELECT {expression} FROM t"
    tree = duckdb.connect().execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0]
    (origin,) = sandbox.origins(json.loads(tree))
    assert bool(origin and origin.get("operands")) is kept


def test_a_visual_draws_values_at_their_decimals_and_tables_them_in_english_notation() -> None:
    columns = [
        {"name": "site", "role": "label", "label": "Site", "places": None},
        {"name": "rate", "role": "value", "label": "Rate", "type": "percent", "places": 1},
        {"name": "staff", "role": "value", "label": "Staff", "type": "count", "places": 0},
    ]
    rows = [["A", 16.07125, 11819], ["B", 4.02882, 6642757]]
    found = datasets.prepared({"key": "q1", "columns": columns, "rows": rows, "truncated": False})
    assert found["rows"][1] == {"site": "B", "rate": "4.0", "staff": "6642757"}
    assert found["table"][1] == {"site": "B", "rate": "4.0", "staff": "6,642,757"}


@pytest.mark.parametrize(
    ("text", "comma"),
    [
        ("Biaya lembur Rp 9.125.000 dan 12,5%", True),
        ("The rate is 1.0901 and the cost 1,250.50", False),
        ("Open in 2024 for 340 people", False),
        ("Either 12.5 or 12,5", False),
    ],
)
def test_a_source_with_the_decimal_comma_says_so_beside_its_text(text: str, comma: bool) -> None:
    source = {"document_id": "d", "filename": "a.pdf", "page_start": 1, "page_end": 1, "text": text}
    assert (DECIMAL_COMMA in format_sources([source])) is comma


@pytest.mark.parametrize(
    ("values", "more"),
    [
        ([(5.0208, 1), (4.95567, 1)], 1),
        ([(1.36092, 1), (1.41286, 1), (1.2, 1)], 1),
        ([(5.02, 1), (5.0201, 1)], 3),
        ([(4.7, 1), (5.5, 1)], 0),
        ([(5.0, 1), (5.0, 1)], 0),
        ([], 0),
    ],
)
def test_values_that_differ_but_round_alike_take_the_fewest_decimals_that_part_them(
    values: list[tuple[float, int]], more: int
) -> None:
    assert number_formats.apart(values) == more


def test_a_currencys_sign_is_any_currency_symbol_an_iso_code_or_rp() -> None:
    written = {"NT$ 1,250.5": 1250.5, "₹100": 100.0, "100 EUR": 100.0, "CHF 7.5": 7.5}
    assert {text: notation.number(text, ".") for text in written} == written
    assert notation.number("Rp 1.000,5", ",") == 1000.5
    assert notation.number("12 kg", ".") is None and notation.number("LOT 12", ".") is None
