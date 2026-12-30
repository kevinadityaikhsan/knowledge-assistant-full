import io
import zipfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from xml.etree import ElementTree

import openpyxl
import pytest
from bson import ObjectId
from held import with_statements
from openpyxl.worksheet.filters import AutoFilter, FilterColumn, Filters
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.table import Table as NamedTable

from knowledge_assistant.chat.citations import build_citations
from knowledge_assistant.documents import spreadsheets as native
from knowledge_assistant.documents.citations import citation_out
from knowledge_assistant.indexing import extract, pipeline
from knowledge_assistant.indexing.chunking import chunk_sheets
from knowledge_assistant.lineage import acting
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.usage.tracker import UsageTracker


@pytest.fixture(autouse=True)
def run() -> Iterator[None]:
    """Each test runs in one indexing run, whose activity every kept answer names."""
    with acting("tables-run"):
        yield


def workbook() -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Values"
    sheet.merge_cells("A1:C1")
    sheet["A1"] = "Test values"
    for coordinate, value, fmt in [
        ("B2", 0, "0.0"),
        ("B3", 1.235, "0.00"),
        ("B4", 0.125, "0.0%"),
        ("B5", 7, "0000"),
        ("B6", "=B2+B3", "0.00"),
        ("B7", "=1+1", "General"),
        ("B8", "#N/A", "General"),
        ("B9", datetime(2024, 2, 3), "yyyy-mm-dd"),
        ("B10", '=IF(B2=0,"","x")', "General"),
        ("B11", ArrayFormula(ref="B11", text="=SUM(B2:B3)"), "0.00"),
    ]:
        sheet[coordinate] = value
        sheet[coordinate].number_format = fmt
    sheet.row_dimensions[3].hidden = True
    book.create_sheet("Hidden").sheet_state = "hidden"
    data = io.BytesIO()
    book.save(data)
    output = io.BytesIO()
    with zipfile.ZipFile(data) as original, zipfile.ZipFile(output, "w") as saved:
        for name in original.namelist():
            content = original.read(name)
            if name == "xl/worksheets/sheet1.xml":
                root = ElementTree.fromstring(content)
                cell = root.find(f'.//{native.NS}c[@r="B6"]')
                cell.find(native.NS + "v").text = "1.235"
                root.find(f'.//{native.NS}c[@r="B10"]').set("t", "str")
                root.find(f'.//{native.NS}c[@r="B11"]/{native.NS}v').text = "1.235"
                content = ElementTree.tostring(root)
            saved.writestr(name, content)
    return output.getvalue()


def test_native_values_formats_caches_merges_and_hidden_content() -> None:
    sheets = native.read(workbook(), "xlsx")
    sheet = sheets[0]
    cells = {c.coordinate: c for row in sheet.rows for c in row}
    assert [s.name for s in sheets] == ["Values", "Hidden"]
    assert sheets[1].hidden and sheet.merged == ["A1:C1"]
    assert "B1" not in cells
    assert cells["B2"].value == 0 and cells["B2"].text == "0.0"
    assert cells["B3"].text == "1.24" and cells["B3"].hidden
    assert cells["B4"].text == "12.5%" and cells["B5"].text == "0007"
    assert cells["B6"].value == 1.235 and cells["B6"].formula == "=B2+B3"
    assert cells["B7"].error == "formula result not cached"
    assert cells["B8"].error == "#N/A"
    assert cells["B9"].value == datetime(2024, 2, 3)
    assert cells["B10"].value == "" and cells["B10"].error is None
    assert cells["B11"].formula == "=SUM(B2:B3)" and cells["B11"].value == 1.235


def test_csv_preserves_identifiers_empty_cells_quotes_and_missing_markers() -> None:
    sheet = native.read(b'\xef\xbb\xbfCode;Value;Note\n0012;0;"two\nlines"\n0013;;NA\n', "csv")[0]
    cells = {c.coordinate: c for row in sheet.rows for c in row}
    # A plain number is a number, while a code with a leading zero stays text.
    assert cells["A2"].value == "0012" and cells["B2"].value == 0 and cells["B2"].text == "0"
    assert cells["C2"].text == "two\nlines"
    assert "B3" not in cells and cells["C3"].value == "NA"


RUPIAH = '_-"Rp"* #,##0_-;-"Rp"* #,##0_-;_-"Rp"* "-"_-;_-@_-'
ACCOUNTING = r'_("Rp"* #,##0.00_);_("Rp"* \(#,##0.00\);_("Rp"* "-"??_);_(@_)'


@pytest.mark.parametrize(
    ("value", "code", "text"),
    [
        (4.02882, "0.0", "4.0"),
        (1234567, "#,##0", "1,234,567"),
        (1500000, RUPIAH, "Rp 1,500,000"),
        (-1500000, RUPIAH, "-Rp 1,500,000"),
        (0, RUPIAH, "Rp -"),
        (-1234.5, ACCOUNTING, "Rp (1,234.50)"),
        (0, ACCOUNTING, "Rp -"),
        (1234.5, "[$Rp-421]#,##0.00", "Rp1.234,50"),
        (1234, "[$-421]#,##0", "1.234"),
        (1500000, "#,##0,", "1,500"),
        (2500000, '0.0,,"M"', "2.5M"),
        (0.125, "0.0%", "12.5%"),
        (12.3, '0.0"%"', "12.3%"),
        (-3, "0.0;[Red]-0.0", "-3.0"),
        (-1234, "#,##0;(#,##0)", "(1,234)"),
        (1234.5, "$#,##0.00", "$1,234.50"),
        (-5, "$#,##0", "-$5"),
        (7, "00000", "00007"),
        (1.25, "0.0#", "1.25"),
        (1, "0.0#", "1.0"),
        (0.5, "#.00", ".50"),
        (5, "000,000", "000,005"),
        (1234, "0.00,", "1.23"),
        (0.1607125, "0.00%", "16.07%"),
        # Without a format, a number reads as written, and a calculation keeps three digits.
        (0.1234, "General", "0.1234"),
        (1.0832, "General", "1.0832"),
        (16.07125, "General", "16.1"),
        (0.1607125, "General", "0.161"),
        (0.30000000000000004, "General", "0.3"),
        (1234.56789, "General", "1234.6"),
        (1234.56, "[$Rp-2000421]#,##0.00", "Rp1.234,56"),
        # Excel keeps the sign of a negative value that rounds to zero.
        (-0.004, "0.0", "-0.0"),
        (-0.004, '#,##0;(#,##0);"-"', "(0)"),
    ],
)
def test_company_number_formats_render_as_the_sheet_displays_them(
    value: float, code: str, text: str
) -> None:
    assert native.shown(value, code) == (text, True)


@pytest.mark.parametrize(
    "code", ["0.00E+00", "yyyy-mm-dd", "[>=100]0;0.0", "000-000", "0@", "0.0.0"]
)
def test_unsupported_formats_retain_raw_values_and_format(code: str) -> None:
    assert native.shown(12345, code) == (f"12345 [format: {code}]", False)


def test_optional_ooxml_addresses_use_row_and_column_order() -> None:
    original = io.BytesIO(workbook())
    output = io.BytesIO()
    with zipfile.ZipFile(original) as source, zipfile.ZipFile(output, "w") as target:
        for name in source.namelist():
            content = source.read(name)
            if name == "xl/worksheets/sheet1.xml":
                root = ElementTree.fromstring(content)
                for row in root.findall(native.NS + "sheetData/" + native.NS + "row"):
                    row.attrib.pop("r", None)
                root.find(f'.//{native.NS}c[@r="B2"]').attrib.pop("r")
                content = ElementTree.tostring(root)
            target.writestr(name, content)
    cell = native.read(output.getvalue(), "xlsx")[0].rows[1][0]
    assert cell.coordinate == "A2" and cell.value == 0


async def test_native_summary_samples_worksheets_instead_of_every_row_chunk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sheets = [native.Sheet("One", 1), native.Sheet("Two", 2)]
    prepared = [
        {"worksheet": sheet.name, "text": sheet.name} for sheet in sheets for _ in range(500)
    ]
    monkeypatch.setattr(native, "read", lambda *args: sheets)
    monkeypatch.setattr(pipeline, "chunk_sheets", lambda *args: prepared)
    monkeypatch.setattr(pipeline.storage, "get_file", AsyncMock(return_value=b"source"))
    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=AsyncMock()))
    monkeypatch.setattr(pipeline, "index_tables", AsyncMock(return_value=0))
    texts, chunks = await pipeline._read_document(
        {
            "_id": ObjectId(),
            "source_format": "xlsx",
            "page_count": 2,
            "processing": {"round": 0, "attempts": 1},
        }
    )
    assert texts == ["One", "Two"] and chunks is prepared


def test_real_workbook_values_ranges_and_citation_metadata() -> None:
    source = (
        Path(__file__).resolve().parents[3]
        / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
    )
    sheets = native.read(source.read_bytes(), "xlsx")
    assert len(sheets) == 18
    assert sum(len(row) for s in sheets for row in s.rows) == 9328
    assert (
        sum(isinstance(c.value, (int, float)) for s in sheets for row in s.rows for c in row)
        == 8014
    )
    chunks = chunk_sheets(sheets)
    assert all(c["page_start"] == c["page_end"] for c in chunks)
    assert any("<td>1,596</td>" in c["text"] for c in chunks if c["worksheet"] == "Table 9")
    assert any("<td>4.7</td>" in c["text"] for c in chunks if c["worksheet"] == "Table 1.1")
    source_chunk = {
        **chunks[-1],
        "document_id": "a" * 24,
        "filename": source.name,
        "chunk_id": "chunk",
    }
    citation = citation_out(build_citations("Supported. [1]", [source_chunk])[0], {})
    assert citation["worksheet"] == "Table 9"
    assert citation["cell_range"] == source_chunk["cell_range"] and "cells" not in citation
    # A query that read too many rows keeps its empty cell list, which the reader sees as such.
    queried = {**source_chunk, "chunk_id": None, "cells": []}
    assert citation_out(build_citations("Worked out. [1]", [queried])[0], {})["cells"] == []


def test_corrupt_expanded_and_oversized_inputs_fail_without_partial_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ApiError, match="could not be read"):
        native.read(b"PK not a workbook", "xlsx")
    monkeypatch.setattr(native, "MAX_EXPANDED_BYTES", 100)
    with pytest.raises(ApiError, match="expanded"):
        native.read(workbook(), "xlsx")
    monkeypatch.setattr(native, "MAX_CELLS", 2)
    with pytest.raises(ApiError, match="populated"):
        native.read(b"A,B\n1,2\n", "csv")
    with pytest.raises(ApiError, match="no populated"):
        chunk_sheets(native.read(b"", "csv"))
    monkeypatch.setattr(native, "MAX_SCAN_CELLS", 2)
    with pytest.raises(ApiError, match="row/column"):
        native.read(b"\n\n\n", "csv")


def test_nonstandard_zip_compression_is_rejected_before_workbook_loading() -> None:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_BZIP2) as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")
    with pytest.raises(ApiError, match="unsupported ZIP compression"):
        native.read(data.getvalue(), "xlsx")


async def test_table_rows_are_not_extracted_while_worksheet_text_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty = extract.Extraction(entities=[], facts=[])
    model = AsyncMock()
    model.with_structured_output = lambda *a, **k: model
    model.ainvoke.return_value = empty
    monkeypatch.setattr(extract, "chat_model", lambda *a, **k: model)
    progress = AsyncMock()
    rows = {"worksheet": "Values", "section": "Values", "kind": "rows"}
    rows, notes = with_statements(
        [
            {**rows, "text": "<table><tr><td>0</td></tr></table>"},
            {**rows, "text": "<p>Figures are provisional.</p>", "kind": "text"},
        ]
    )
    result = await extract.extract([rows, notes], {}, UsageTracker(), progress)
    assert result == [([], []), ([], [])]
    model.ainvoke.assert_awaited_once()
    assert "provisional" in model.ainvoke.await_args.args[0][1][1]


@pytest.mark.parametrize("target", ["/xl/tables/../../xl/workbook.xml", "../../xl/workbook.xml"])
def test_table_targets_that_leave_the_tables_folder_are_refused(target: str) -> None:
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="r1" Type="http://x/table" Target="{target}"/></Relationships>'
    )
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as workbook:
        workbook.writestr("xl/worksheets/_rels/sheet1.xml.rels", rels)
    with pytest.raises(ApiError, match="invalid table reference"):
        native.table_definitions(archive.getvalue())


def test_number_formats_longer_than_excel_allows_are_refused() -> None:
    assert native.shown(1, "0" * native.MAX_FORMAT_CHARS)[0] == "1".zfill(native.MAX_FORMAT_CHARS)
    with pytest.raises(ApiError, match="number format"):
        native.shown(1, "0" * (native.MAX_FORMAT_CHARS + 1))


def test_a_table_part_claimed_twice_is_refused() -> None:
    relation = '<Relationship Id="r{}" Type="http://x/table" Target="../tables/table1.xml"/>'
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{relation.format(1)}{relation.format(2)}</Relationships>"
    )
    table = f'<table xmlns="{native.NS[1:-1]}" displayName="Costs" ref="A1:B2"/>'
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as workbook:
        workbook.writestr("xl/worksheets/_rels/sheet1.xml.rels", rels)
        workbook.writestr("xl/tables/table1.xml", table)
    with pytest.raises(ApiError, match="invalid table reference"):
        native.table_definitions(archive.getvalue())


def test_named_tables_beyond_their_share_of_the_catalog_are_refused() -> None:
    columns = "".join(f'<tableColumn id="{n}" name="Column {n:05d}"/>' for n in range(1500))
    table = f'<table xmlns="{native.NS[1:-1]}" displayName="Wide" ref="A1:B2">{columns}</table>'
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Type="http://x/table" Target="../tables/table1.xml"/>'
        "</Relationships>"
    )
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as workbook:
        workbook.writestr("xl/worksheets/_rels/sheet1.xml.rels", rels)
        workbook.writestr("xl/tables/table1.xml", table)
    with pytest.raises(ApiError, match="named tables"):
        native.table_definitions(archive.getvalue())


def test_a_named_table_without_a_display_name_takes_its_name_or_its_number() -> None:
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Type="http://x/table" Target="../tables/table1.xml"/>'
        '<Relationship Id="r2" Type="http://x/table" Target="../tables/table2.xml"/>'
        "</Relationships>"
    )
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as workbook:
        workbook.writestr("xl/worksheets/_rels/sheet1.xml.rels", rels)
        workbook.writestr(
            "xl/tables/table1.xml", f'<table xmlns="{native.NS[1:-1]}" name="Costs" ref="A1:B2"/>'
        )
        workbook.writestr("xl/tables/table2.xml", f'<table xmlns="{native.NS[1:-1]}" ref="D1:E2"/>')
    [tables] = native.table_definitions(archive.getvalue()).values()
    assert [table["name"] for table in tables] == ["Costs", "table 2"]


def test_a_percent_cell_holds_the_percentage_its_sheet_shows() -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    for value, code in ((0.1607125, "0.0%"), (0.5, "0%"), (16.1, "0.0"), (True, "0%")):
        sheet.append([value])
        sheet.cell(sheet.max_row, 1).number_format = code
    data = io.BytesIO()
    book.save(data)
    cells = [row[0] for row in native.read(data.getvalue(), "xlsx")[0].rows]
    assert [cell.value for cell in cells] == [16.07125, 50, 16.1, True]
    assert [cell.text for cell in cells[:3]] == ["16.1%", "50%", "16.1"]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252"])
def test_a_csv_reads_the_same_in_each_encoding_excel_saves(encoding: str) -> None:
    text = "Nama;Biaya\nCafé “Kopi” – £5;1.250,50\n"
    (header, row) = native.read(text.encode(encoding), "csv")[0].rows
    assert [cell.value for cell in header] == ["Nama", "Biaya"]
    assert (row[0].value, row[1].value) == ("Café “Kopi” – £5", 1250.5)


def test_a_csv_in_neither_encoding_is_refused_rather_than_read_with_replaced_signs() -> None:
    # 0x81 is a byte Windows-1252 leaves undefined, and no UTF-8 text holds it here.
    with pytest.raises(ApiError, match="isn't UTF-8 or Windows-1252"):
        native.read("Nama;Biaya\nCaf\u00e9;5\n".encode("cp1252") + b"\x81", "csv")


def test_a_file_that_only_calls_itself_a_csv_is_refused() -> None:
    with pytest.raises(ApiError, match="isn't text"):
        native.read(b"\x89PNG\r\n\x00\x01", "csv")


def test_a_csv_number_reads_as_written_unless_it_is_a_long_calculation() -> None:
    cells = native.read(b"Area,Rate\nLeeds,11.492371\nYork,0.1234\n", "csv")[0].rows
    assert [(row[1].value, row[1].text) for row in cells[1:]] == [
        (11.492371, "11.5"),
        (0.1234, "0.1234"),
    ]


def test_rows_a_filter_or_a_closed_group_folds_away_are_not_hidden() -> None:
    book = openpyxl.Workbook()
    for title in ("Filtered", "Named table", "Buttons only"):
        sheet = book.create_sheet(title) if title != "Filtered" else book.active
        for row in (["Region", "Sales"], *([f"Region {n}", n] for n in range(6))):
            sheet.append(row)
        sheet.row_dimensions[3].hidden = True
        sheet.row_dimensions[9].hidden = sheet.row_dimensions[10].hidden = True
        sheet.row_dimensions[10].outlineLevel = 1
    column = FilterColumn(colId=0, filters=Filters(filter=["Region 0"]))
    book.worksheets[0].auto_filter.ref = "A1:B7"
    book.worksheets[0].auto_filter.filterColumn.append(column)
    table = NamedTable(displayName="Sales", ref="A1:B7")
    table.autoFilter = AutoFilter(ref="A1:B7", filterColumn=[column])
    book.worksheets[1].add_table(table)
    book.worksheets[2].auto_filter.ref = "A1:B7"
    data = io.BytesIO()
    book.save(data)
    sheets = native.read(data.getvalue(), "xlsx")
    assert [sheet.hidden_rows for sheet in sheets] == [{9}, {9}, {3, 9}]
    # A filter's buttons declare a list as a named table does, whose top row names its columns.
    assert [sheet.lists for sheet in sheets] == [["A1:B7"]] * 3
