"""Every number's way from its source to the exact value queries use and the text readers see."""

import io

import openpyxl
import pytest

from knowledge_assistant.chat.prompts import OTHER_NOTATION, format_sources
from knowledge_assistant.documents import notation, spreadsheets
from knowledge_assistant.tables import passages, store, structure
from knowledge_assistant.tables.layout import layout
from knowledge_assistant.visualizations import charts, statements
from knowledge_assistant.visualizations.design import Frame, Series


def _column(sheet: spreadsheets.Sheet) -> tuple[list, list, int | None]:
    """The second column's stored values, displayed texts and decimals."""
    found = layout(sheet)
    assert found is not None
    table = structure._fallback(found)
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
        (["1,250", "3,400"], "", [1250, 3400]),
        (["(1,250)", "-3,400"], "", [-1250, -3400]),
        (["12,5%", "7,25%"], "", [12.5, 7.25]),
        (["0.1234", "1.0832"], "", [0.1234, 1.0832]),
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
    assert notation.in_language(english, "en") == english
    assert notation.in_language("Rp1,234.50", "id") == "Rp1.234,50"


def test_a_visual_shows_its_values_in_the_answers_notation() -> None:
    series = Series("Rate", [16.07125, 11819], ["16.1%", "11,819"], [None, None], "")
    frame = Frame("compare", ["A", "B"], False, [series], "measure")
    charts._in_language(frame, "id")
    assert series.shown == ["16,1%", "11.819"]


@pytest.mark.parametrize(
    ("value", "english", "indonesian"),
    [
        (1.0901, "1.0901", "1,0901"),
        (1250, "1250", "1250"),
        (60499999.5, "60,499,999.5", "60.499.999,5"),
        (-0.25, "-0.25", "-0,25"),
    ],
)
def test_a_query_result_reaches_the_model_as_the_answer_writes_it(
    value: float, english: str, indonesian: str
) -> None:
    assert notation.spelled(value, "en") == english
    assert notation.spelled(value, "id") == indonesian


def test_the_facts_of_a_visual_keep_names_and_change_numbers() -> None:
    stated = {"largest": "Version 1.2", "values": {"Version 1.2": "5.3"}, "first": "5.3 in 2014/15"}
    assert statements.in_language(stated, "id") == {
        "largest": "Version 1.2",
        "values": {"Version 1.2": "5,3"},
        "first": "5,3 in 2014/15",
    }


@pytest.mark.parametrize(
    ("text", "english", "indonesian"),
    [
        ("Biaya lembur Rp 9.125.000 dan 12,5%", True, False),
        ("The rate is 1.0901 and the cost 1,250.50", False, True),
        ("Open in 2024 for 340 people", False, False),
        ("Either 12.5 or 12,5", False, False),
    ],
)
def test_a_source_in_the_other_notation_says_so_beside_its_text(
    text: str, english: bool, indonesian: bool
) -> None:
    source = {"document_id": "d", "filename": "a.pdf", "page_start": 1, "page_end": 1, "text": text}
    assert (OTHER_NOTATION["en"] in format_sources([source], "en")) is english
    assert (OTHER_NOTATION["id"] in format_sources([source], "id")) is indonesian
