import io
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from xml.etree import ElementTree

import openpyxl
import pytest
from botocore.exceptions import ClientError
from bson import ObjectId
from openpyxl.worksheet.formula import ArrayFormula

from knowledge_assistant.chat import tables
from knowledge_assistant.chat.citations import build_citations
from knowledge_assistant.chat.tables import Filter, Operation, calculate
from knowledge_assistant.documents import spreadsheets as native
from knowledge_assistant.documents.citations import citation_out
from knowledge_assistant.indexing import extract, pipeline
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.usage.tracker import UsageTracker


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
    assert cells["A2"].value == "0012" and cells["B2"].value == "0"
    assert cells["C2"].text == "two\nlines"
    assert "B3" not in cells and cells["C3"].value == "NA"


@pytest.mark.parametrize("code", ["0.0;[Red]-0.0", "0,", "0.00E+00", '0.0"%"'])
def test_unsupported_formats_retain_raw_values_and_format(code: str) -> None:
    assert native.display(12345, code) == f"12345 [format: {code}]"


def test_duplicate_cells_and_exact_cell_reads_are_rejected() -> None:
    with pytest.raises(ValueError, match="unique"):
        calculate(numbers(), operation(cells=["B2", "B2"]))
    with pytest.raises(ValueError, match="range and columns"):
        calculate(numbers(), operation(operation="count", cells=["B2"]))


@pytest.mark.parametrize("text", ["(1,234.56)", "($500)", "123.45-", "Q-1", "2 million"])
def test_ambiguous_signs_identifiers_and_units_are_not_numeric(text: str) -> None:
    with pytest.raises(ValueError, match="ambiguous"):
        tables._number(native.Cell("B2", text, text), "raw")


def test_numeric_currency_signs_and_percentage_precision() -> None:
    for text in ["-$100.00", "$-100.00", "-£100.00"]:
        assert tables._number(native.Cell("B2", text, text), "raw") == -100
    cell = native.Cell("B2", "12.5%", "12.5%")
    assert str(tables._number(cell, "raw")) == "0.125"
    assert str(tables._number(cell, "displayed")) == "12.5"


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
    monkeypatch.setattr(native, "chunks", lambda *args: prepared)
    monkeypatch.setattr(pipeline.storage, "get_source", AsyncMock(return_value=b"source"))
    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=AsyncMock()))
    texts, chunks = await pipeline._read_document(
        {
            "_id": ObjectId(),
            "source_format": "xlsx",
            "page_count": 2,
            "original_available": True,
            "processing": {"attempts": 1},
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
    chunks = native.chunks(sheets)
    assert all(c["page_start"] == c["page_end"] for c in chunks)
    assert any('AD14="1,596"' in c["text"] for c in chunks if c["worksheet"] == "Table 9")
    assert any('I17="4.7"' in c["text"] for c in chunks if c["worksheet"] == "Table 1.1")
    comparison = calculate(
        next(s for s in sheets if s.name == "Table 1.1"),
        operation(
            worksheet="Table 1.1",
            cell_range="I28:I50",
            columns=["I"],
            cells=["I50", "I28"],
            operation="difference",
            precision="displayed",
        ),
    )
    assert comparison["result"] == {"value": "6.1", "approximate": False}
    source_chunk = {
        **chunks[-1],
        "document_id": "a" * 24,
        "filename": source.name,
        "chunk_id": "chunk",
    }
    citation = citation_out(build_citations("Supported. [1]", [source_chunk])[0])
    assert citation["worksheet"] == "Table 9"
    assert citation["cell_range"] == source_chunk["cell_range"]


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
        native.chunks(native.read(b"", "csv"))
    monkeypatch.setattr(native, "MAX_SCAN_CELLS", 2)
    with pytest.raises(ApiError, match="row/column"):
        native.read(b"\n\n\n", "csv")


def test_nonstandard_zip_compression_is_rejected_before_workbook_loading() -> None:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_BZIP2) as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")
    with pytest.raises(ApiError, match="unsupported ZIP compression"):
        native.read(data.getvalue(), "xlsx")


def operation(**changes: object) -> Operation:
    return Operation.model_validate(
        {
            "document_id": "a" * 24,
            "worksheet": "Numbers",
            "cell_range": "A2:B31",
            "operation": "sum",
            "columns": ["B", "A"],
            "cells": [],
            "filters": [],
            "precision": "raw",
            "descending": True,
            "limit": 3,
            **changes,
        }
    )


def numbers() -> native.Sheet:
    return native.Sheet(
        "Numbers",
        1,
        rows=[
            [native.Cell(f"A{i + 1}", f"Row {i}", f"Row {i}"), native.Cell(f"B{i + 1}", i, str(i))]
            for i in range(1, 31)
        ],
    )


def test_calculations_cover_complete_ranges_and_rank_before_limiting_output() -> None:
    sheet = numbers()
    assert calculate(sheet, operation())["result"] == {"value": "465", "approximate": False}
    result = calculate(sheet, operation(operation="rank"))
    assert result["matched_rows"] == 30 and not result["complete_output"]
    assert [row["B"]["raw"] for row in result["rows"]] == ["30", "29", "28"]
    result = calculate(sheet, operation(filters=[Filter(column="B", operator="gt", value="28")]))
    assert result["result"]["value"] == "59"


def test_precision_errors_missing_cells_and_scope_are_explicit() -> None:
    sheet = numbers()
    sheet.rows[0][1] = native.Cell("B2", 1.235, "1.24")
    raw = calculate(sheet, operation(cells=["B2", "B3"], operation="difference"))
    shown = calculate(
        sheet, operation(cells=["B2", "B3"], operation="difference", precision="displayed")
    )
    assert raw["result"]["value"] == "-0.765" and shown["result"]["value"] == "-0.76"
    with pytest.raises(ValueError, match="outside"):
        calculate(sheet, operation(cell_range="A1:B50"))
    sheet.rows[1].pop()
    with pytest.raises(ValueError, match="missing"):
        calculate(sheet, operation())
    sheet.rows[1].append(native.Cell("B3", "#N/A", "[#N/A]", error="#N/A"))
    with pytest.raises(ValueError, match="error"):
        calculate(sheet, operation())
    sheet.rows[1][1] = native.Cell("B3", "1,5", "1,5")
    with pytest.raises(ValueError, match="ambiguous"):
        calculate(sheet, operation())


async def test_native_chunks_do_not_invoke_per_cell_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = AsyncMock()
    model.with_structured_output = lambda *a, **k: model
    monkeypatch.setattr(extract, "chat_model", lambda *a, **k: model)
    progress = AsyncMock()
    result = await extract.extract(
        [{"worksheet": "Values", "text": "B2=0"}], {}, UsageTracker(), progress
    )
    assert result == [extract.Extraction(entities=[], facts=[])]
    model.ainvoke.assert_not_awaited()
    progress.assert_awaited_once_with(1)


async def test_table_plans_cannot_read_an_unselected_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selected = {"_id": ObjectId("a" * 24), "filename": "Selected.xlsx", "source_format": "xlsx"}
    lookup = SimpleNamespace(to_list=AsyncMock(return_value=[selected]))
    monkeypatch.setattr(tables, "documents", SimpleNamespace(find=lambda *a, **k: lookup))
    model = SimpleNamespace(
        ainvoke=AsyncMock(
            return_value=tables.Discovery(
                inspections=[
                    tables.Inspection(
                        document_id="b" * 24, worksheet="Numbers", cell_range="A2:B31"
                    )
                ]
            )
        )
    )
    model.with_structured_output = lambda *a, **k: model
    monkeypatch.setattr(tables, "chat_model", lambda *a: model)
    original = AsyncMock()
    monkeypatch.setattr(tables.storage, "get_source", original)
    sources = [{"document_id": "a" * 24, "worksheet": "Numbers", "text": "A2=1"}]
    with pytest.raises(ApiError, match="outside"):
        await tables.enrich(
            {"space_ids": ["default"], "analysis": SimpleNamespace(question="Total?")}, sources
        )
    original.assert_not_awaited()


@pytest.mark.parametrize("unavailable", [False, True])
async def test_table_results_retain_excerpts_and_handle_source_removal(
    monkeypatch: pytest.MonkeyPatch,
    unavailable: bool,
) -> None:
    selected = {"_id": ObjectId("a" * 24), "filename": "Selected.xlsx", "source_format": "xlsx"}
    lookup = SimpleNamespace(to_list=AsyncMock(return_value=[selected]))
    monkeypatch.setattr(tables, "documents", SimpleNamespace(find=lambda *a, **k: lookup))
    model = SimpleNamespace(
        ainvoke=AsyncMock(
            side_effect=[
                tables.Discovery(
                    inspections=[
                        tables.Inspection(
                            document_id="a" * 24, worksheet="Numbers", cell_range="A2:B31"
                        )
                    ]
                ),
                tables.Plan(operations=[operation()]),
            ]
        )
    )
    model.with_structured_output = lambda *a, **k: model
    monkeypatch.setattr(tables, "chat_model", lambda *a: model)
    failure = ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject") if unavailable else None
    monkeypatch.setattr(
        tables.storage, "get_source", AsyncMock(return_value=b"source", side_effect=failure)
    )
    monkeypatch.setattr(native, "read", lambda *a: [numbers()])
    sources = [{"document_id": "a" * 24, "worksheet": "Numbers", "text": "Other relevant rows"}]
    result, error = await tables.enrich(
        {"space_ids": ["default"], "analysis": SimpleNamespace(question="Total?")}, sources
    )
    assert sources[0] in result
    if unavailable:
        assert error and len(result) == 1
    else:
        assert error is None and '"value": "465"' in result[0]["text"]


def test_repeated_worksheet_context_compacts_without_dropping_rows_or_sources() -> None:
    context = "Worksheet: Values\nOpening rows:\nA1=Name\nRows:\n"
    sources = [
        {"document_id": "a", "worksheet": "Values", "text": context + f"A{i}={i}"}
        for i in range(2, 5)
    ]
    result = native.compact_sources(sources)
    assert len(result) == 3 and result[0]["text"] == sources[0]["text"]
    assert [s["text"] for s in result[1:]] == ["A3=3", "A4=4"]
    assert native.compact_sources(result) == result


def test_numeric_filters_leave_out_blank_cells_and_still_reject_text() -> None:
    sheet = numbers()
    sheet.rows[0][1] = native.Cell("B2", None, "")
    count = operation(operation="count", filters=[Filter(column="B", operator="lt", value="3")])
    assert calculate(sheet, count)["result"]["value"] == "1"
    sheet.rows[1][1] = native.Cell("B3", "n/a", "n/a")
    with pytest.raises(ValueError, match="ambiguous"):
        calculate(sheet, count)


def test_repeated_worksheet_context_bounds_its_merged_spans() -> None:
    sheet = numbers()
    sheet.merged = [f"A{row}:C{row}" for row in range(1, 2200)]
    context = native.sheet_context(sheet)
    assert len(context) < 6000 and "(2199 spans)" in context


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
    assert native.display(1, "0" * native.MAX_FORMAT_CHARS) == "1".zfill(native.MAX_FORMAT_CHARS)
    with pytest.raises(ApiError, match="number format"):
        native.display(1, "0" * (native.MAX_FORMAT_CHARS + 1))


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
