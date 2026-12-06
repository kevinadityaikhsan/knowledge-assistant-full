"""Native spreadsheet values, display formats and worksheet/cell evidence."""

import csv
import io
import json
import math
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from functools import cached_property
from xml.etree.ElementTree import Element

import openpyxl
import xlrd
from defusedxml.ElementTree import fromstring, iterparse
from openpyxl.utils.cell import get_column_letter, range_boundaries

from knowledge_assistant.documents import notation, number_formats, packages
from knowledge_assistant.shared.errors import ApiError

FORMATS = {"xlsx", "xls", "csv"}
MAX_CELLS = 250_000
MAX_SCAN_CELLS = 2_000_000
MAX_EVIDENCE_CHARS = 8_000_000
# The repeated worksheet context stays well inside the 24,000-character excerpt limit.
MAX_MERGED_CHARS = 2000
# Excel's own limit for a number format code.
MAX_FORMAT_CHARS = 255
# A workbook's named tables share the space's table catalog, which holds 200,000 characters.
MAX_TABLE_CHARS = 20_000
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def invalid(message: str) -> ApiError:
    return ApiError(422, "SPREADSHEET_INVALID", message)


def shown(value: object, number_format: str) -> tuple[str, bool]:
    """The value as the sheet displays it, and whether its number format was understood."""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat(), True
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return ("" if value is None else str(value)), True
    if (isinstance(value, float) and not math.isfinite(value)) or (
        isinstance(value, Decimal) and not value.is_finite()
    ):
        return f"{value} [non-finite]", False
    if len(number_format) > MAX_FORMAT_CHARS:
        raise invalid("The workbook contains a number format longer than Excel allows.")
    text = number_formats.render(value, number_format)
    if text is None:
        return f"{value} [format: {number_format}]", False
    return text, True


def scaled(value: object, number_format: str) -> object:
    """A cell's value, where a number has the scale its format shows."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return value
    return number_formats.scaled(value, number_format)


@dataclass(slots=True)
class Cell:
    coordinate: str
    value: object
    text: str
    number_format: str = "General"
    formula: str | None = None
    error: str | None = None
    hidden: bool = False
    # Whether the text is what the sheet displays, which a number format beyond the rules is not.
    rendered: bool = True


@dataclass
class Sheet:
    name: str
    page: int
    rows: list[list[Cell]] = field(default_factory=list)
    merged: list[str] = field(default_factory=list)
    hidden: bool = False
    tables: list[dict] = field(default_factory=list)
    # The rows and columns the author hid, by number, not those a filter or closed group folds away.
    hidden_rows: set[int] = field(default_factory=set)
    hidden_columns: set[int] = field(default_factory=set)
    # The table region a slice of the sheet holds, empty for a whole sheet.
    region: str = ""

    @cached_property
    def cell_range(self) -> str:
        bounds = [range_boundaries(c.coordinate) for row in self.rows for c in row]
        if not bounds:
            return "A1:A1"
        return (
            f"{get_column_letter(min(b[0] for b in bounds))}{min(b[1] for b in bounds)}:"
            f"{get_column_letter(max(b[2] for b in bounds))}{max(b[3] for b in bounds)}"
        )


def _narrowed(auto_filter: Element) -> list[str]:
    """The range of a filter that is set, as filter buttons alone hide no rows."""
    return [auto_filter.get("ref", "A1")] if any(map(len, auto_filter)) else []


def _outside(rows: set[int], ranges: list[str]) -> set[int]:
    spans = [range_boundaries(ref)[1::2] for ref in ranges]
    return {row for row in rows if not any(top <= row <= bottom for top, bottom in spans)}


def table_definitions(data: bytes) -> dict[str, list[dict]]:
    """Reads named Excel table ranges and columns without loading worksheet cells."""
    result: dict[str, list[dict]] = {}
    # Each table part belongs to one worksheet, so each is read once.
    claimed: set[str] = set()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if not re.fullmatch(r"xl/worksheets/_rels/[^/]+\.xml.rels", name):
                continue
            tables = []
            for relation in fromstring(archive.read(name)):
                if not relation.get("Type", "").endswith("/table"):
                    continue
                target = relation.get("Target", "")
                # An absolute target starts at the package root and a relative one at the sheet.
                base = "" if target.startswith("/") else "xl/worksheets"
                path = posixpath.normpath(posixpath.join(base, target.lstrip("/")))
                if not path.startswith("xl/tables/") or path in claimed:
                    raise invalid("The workbook contains an invalid table reference.")
                claimed.add(path)
                table = fromstring(archive.read(path))
                tables.append(
                    {
                        "name": table.get("displayName")
                        or table.get("name")
                        or f"table {len(tables) + 1}",
                        "cell_range": table.attrib["ref"],
                        "columns": [c.attrib["name"] for c in table.iter(NS + "tableColumn")],
                        "filtered": [
                            ref
                            for found in table.iter(NS + "autoFilter")
                            for ref in _narrowed(found)
                        ],
                    }
                )
            result["xl/worksheets/" + name.rsplit("/", 1)[1][:-5]] = tables
    if len(json.dumps(result, ensure_ascii=False)) > MAX_TABLE_CHARS:
        raise invalid("The workbook's named tables exceed 20,000 characters of names and ranges.")
    return result


def _xlsx_metadata(data: bytes) -> dict[str, dict]:
    metadata = {}
    scanned = populated = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if found := packages.problem(archive):
            raise invalid(f"The workbook {found}.")
        for name in archive.namelist():
            if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", name):
                continue
            meta, coordinates = _worksheet_metadata(archive, name, populated)
            if coordinates:
                left = min(c[0] for c in coordinates)
                right = max(c[0] for c in coordinates)
                top = min(c[1] for c in coordinates)
                bottom = max(c[1] for c in coordinates)
                meta["bounds"] = (left, top, right, bottom)
                scanned += (right - left + 1) * (bottom - top + 1)
            else:
                meta["bounds"] = (1, 1, 1, 1)
            populated += len(coordinates)
            if scanned > MAX_SCAN_CELLS or populated > MAX_CELLS:
                raise invalid("The workbook's used ranges exceed the parsing limit.")
            metadata[name] = meta
    return metadata


def _worksheet_metadata(
    archive: zipfile.ZipFile, name: str, populated: int
) -> tuple[dict, list[tuple[int, int]]]:
    meta: dict = {
        "merged": [],
        "hidden_rows": set(),
        "hidden_columns": set(),
        "filtered": [],
        "empty_strings": set(),
    }
    coordinates = []
    with archive.open(name) as source:
        for event, element in iterparse(source, events=("start", "end")):
            if event == "start":
                if element.tag == NS + "row":
                    meta["row"] = int(element.get("r", meta.get("row", 0) + 1))
                    meta["column"] = 1
                continue
            _metadata_element(element, meta, coordinates)
            if populated + len(coordinates) > MAX_CELLS:
                raise invalid("The spreadsheet exceeds 250,000 populated cells.")
            if element.tag in {NS + "c", NS + "row", NS + "mergeCell", NS + "col"}:
                element.clear()
    return meta, coordinates


def _merged(ref: str, meta: dict) -> None:
    """Records a merged range once, refusing one outside the sheet."""
    try:
        left, top, right, bottom = range_boundaries(ref)
    except (TypeError, ValueError):
        raise invalid("The workbook contains an invalid merged range.") from None
    if None in (left, top, right, bottom) or not (
        1 <= left <= right <= 16384 and 1 <= top <= bottom <= 1048576
    ):
        raise invalid("The workbook contains an invalid merged range.")
    if ref not in meta["merged"]:
        meta["merged"].append(ref)


def _metadata_element(element: Element, meta: dict, coordinates: list[tuple[int, int]]) -> None:
    if element.tag == NS + "c":
        coordinate = element.get("r") or f"{get_column_letter(meta['column'])}{meta['row']}"
        left, row, _, _ = range_boundaries(coordinate)
        meta["column"] = left + 1
        if not (1 <= left <= 16384 and 1 <= row <= 1048576):
            raise invalid("The workbook contains an invalid cell address.")
        if not any(element.find(NS + tag) is not None for tag in ("v", "f", "is")):
            return
        coordinates.append((left, row))
        if element.get("t") == "str" and element.find(NS + "f") is not None:
            cached = element.find(NS + "v")
            if cached is not None and not cached.text:
                meta["empty_strings"].add(coordinate)
    elif element.tag == NS + "mergeCell":
        _merged(element.get("ref", ""), meta)
    elif element.tag == NS + "autoFilter":
        meta["filtered"] += _narrowed(element)
    elif element.get("hidden") == "1" and not int(element.get("outlineLevel", 0)):
        _hide(element, meta)


def _hide(element: Element, meta: dict) -> None:
    if element.tag == NS + "row":
        meta["hidden_rows"].add(meta["row"])
    elif element.tag == NS + "col":
        if not 1 <= int(element.attrib["min"]) <= int(element.attrib["max"]) <= 16384:
            raise invalid("The workbook contains an invalid column span.")
        meta["hidden_columns"].update(
            range(int(element.attrib["min"]), int(element.attrib["max"]) + 1)
        )


def _xlsx(data: bytes) -> list[Sheet]:
    metadata = _xlsx_metadata(data)
    definitions = table_definitions(data)
    formulas = openpyxl.load_workbook(io.BytesIO(data), read_only=True, keep_links=False)
    values = None
    try:
        values = openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, data_only=True, keep_links=False
        )
        if len(formulas.sheetnames) != len(formulas.worksheets):
            raise invalid(
                "This workbook contains chart sheets. Upload a PDF export of those pages."
            )
        sheets = []
        for page, sheet in enumerate(formulas.worksheets, 1):
            meta = metadata[sheet._worksheet_path]
            result = Sheet(
                sheet.title, page, merged=meta["merged"], hidden=sheet.sheet_state != "visible"
            )
            result.tables = definitions.get(sheet._worksheet_path, [])
            filtered = meta["filtered"] + [ref for t in result.tables for ref in t["filtered"]]
            meta["hidden_rows"] = _outside(meta["hidden_rows"], filtered)
            result.hidden_rows, result.hidden_columns = meta["hidden_rows"], meta["hidden_columns"]
            left, top, right, bottom = meta["bounds"]
            scope = {"min_row": top, "max_row": bottom, "min_col": left, "max_col": right}
            cached = values[sheet.title].iter_rows(**scope)
            for row, saved in zip(sheet.iter_rows(**scope), cached, strict=True):
                cells = [
                    _xlsx_cell(c, v, meta)
                    for c, v in zip(row, saved, strict=True)
                    if c.value is not None
                ]
                if cells:
                    result.rows.append(cells)
            sheets.append(result)
        return sheets
    finally:
        formulas.close()
        if values is not None:
            values.close()


def _xlsx_cell(cell: object, cached: object, meta: dict) -> Cell:
    formula = None
    if cell.data_type == "f":
        formula = cell.value if isinstance(cell.value, str) else getattr(cell.value, "text", None)
        formula = formula or "[formula text unavailable]"
    value = cached.value if formula else cell.value
    if cell.coordinate in meta["empty_strings"]:
        value = ""
    error = str(value) if cached.data_type == "e" else None
    if formula and value is None:
        error = "formula result not cached"
    text, rendered = (f"[{error}]", True) if error else shown(value, cell.number_format)
    return Cell(
        cell.coordinate,
        scaled(value, cell.number_format),
        text,
        cell.number_format,
        formula,
        error,
        cell.row in meta["hidden_rows"] or cell.column in meta["hidden_columns"],
        rendered,
    )


def _hidden(infos: dict) -> set[int]:
    return {at + 1 for at, info in infos.items() if info.hidden and not info.outline_level}


def _xls(data: bytes) -> list[Sheet]:
    book = xlrd.open_workbook(
        file_contents=data, formatting_info=True, on_demand=True, ragged_rows=True
    )
    try:
        result = []
        scanned = populated = 0
        for page in range(book.nsheets):
            source = book.sheet_by_index(page)
            scanned += source.nrows * source.ncols
            if scanned > MAX_SCAN_CELLS:
                raise invalid("The workbook's used ranges exceed the parsing limit.")
            sheet = Sheet(source.name, page + 1, hidden=bool(source.visibility))
            sheet.hidden_rows = _hidden(source.rowinfo_map)
            sheet.hidden_columns = _hidden(source.colinfo_map)
            sheet.merged = [
                f"{get_column_letter(c + 1)}{r + 1}:{get_column_letter(d)}{s}"
                for r, s, c, d in source.merged_cells
            ]
            for row in range(source.nrows):
                cells = [
                    _xls_cell(book, source, row, col)
                    for col in range(source.row_len(row))
                    if source.cell_type(row, col) not in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}
                ]
                if cells:
                    sheet.rows.append(cells)
                    populated += len(cells)
                    if populated > MAX_CELLS:
                        raise invalid("The spreadsheet exceeds 250,000 populated cells.")
            result.append(sheet)
            book.unload_sheet(page)
        return result
    finally:
        book.release_resources()


def _xls_cell(book: object, sheet: object, row: int, col: int) -> Cell:
    cell = sheet.cell(row, col)
    value = cell.value
    if cell.ctype == xlrd.XL_CELL_DATE:
        value = xlrd.xldate_as_datetime(value, book.datemode)
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        value = bool(value)
    error = (
        xlrd.error_text_from_code.get(cell.value, "Excel error")
        if cell.ctype == xlrd.XL_CELL_ERROR
        else None
    )
    code = book.format_map[book.xf_list[cell.xf_index].format_key].format_str
    hidden = bool(
        getattr(sheet.rowinfo_map.get(row), "hidden", 0)
        or getattr(sheet.colinfo_map.get(col), "hidden", 0)
    )
    text, rendered = (f"[{error}]", True) if error else shown(value, code)
    return Cell(
        f"{get_column_letter(col + 1)}{row + 1}",
        scaled(value, code),
        text,
        code,
        error=error,
        hidden=hidden,
        rendered=rendered,
    )


def _csv_cell(coordinate: str, text: str, mark: str | None) -> Cell:
    value = notation.number(text, mark or ".") if mark or text.strip().isdigit() else None
    if value is None:
        return Cell(coordinate, text, text)
    if value.is_integer() and "%" not in text:
        value = int(value)
    if round(value, number_formats.places(value)) != value:
        text = shown(value, "General")[0]
    return Cell(coordinate, value, text)


def _csv(data: bytes) -> list[Sheet]:
    text = data.decode("utf-8-sig")
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    sheet = Sheet("Sheet1", 1)
    count = scanned = 0
    rows = list(csv.reader(io.StringIO(text, newline=""), dialect))
    mark = notation.decimal_mark(cell for row in rows for cell in row)
    for number, row in enumerate(rows, 1):
        scanned += max(1, len(row))
        if scanned > MAX_SCAN_CELLS or len(row) > 16384:
            raise invalid("The CSV exceeds the row/column parsing limit.")
        cells = [
            _csv_cell(f"{get_column_letter(col)}{number}", text, mark)
            for col, text in enumerate(row, 1)
            if text != ""
        ]
        if cells:
            sheet.rows.append(cells)
        count += len(cells)
        if count > MAX_CELLS:
            raise invalid("The spreadsheet exceeds 250,000 populated cells.")
    return [sheet]


def _read_written_numbers(sheet: Sheet) -> None:
    """Gives each column of numbers that the workbook stores as text their values."""
    columns: dict[str, list[Cell]] = {}
    for row in sheet.rows:
        for cell in row:
            columns.setdefault(cell.coordinate.rstrip("0123456789"), []).append(cell)
    texts = [c.value for cells in columns.values() for c in cells if isinstance(c.value, str)]
    if (mark := notation.decimal_mark(texts)) is None:
        return
    for cells in columns.values():
        found = [(c, notation.number(c.value, mark)) for c in cells if isinstance(c.value, str)]
        first = next((at for at, (_, value) in enumerate(found) if value is not None), None)
        body = found[first:] if first is not None else []
        # A column of plain digits may hold codes, so one of its numbers has to show a mark.
        marked = any(not cell.value.strip().isdigit() for cell, _ in body)
        if marked and all(value is not None for _, value in body):
            for cell, value in body:
                cell.value = value


def read(data: bytes, file_format: str) -> list[Sheet]:
    readers = {"xlsx": _xlsx, "xls": _xls, "csv": _csv}
    try:
        sheets = readers[file_format](data)
        for sheet in sheets:
            _read_written_numbers(sheet)
        if sum(len(row) for s in sheets for row in s.rows) > MAX_CELLS:
            raise invalid("The spreadsheet exceeds 250,000 populated cells.")
        return sheets
    except ApiError:
        raise
    except Exception as error:
        raise invalid(
            "The spreadsheet could not be read. Check its format and cached formula results."
        ) from error


def row_text(row: list[Cell]) -> str:
    return " | ".join(
        f"{c.coordinate}={json.dumps(c.text, ensure_ascii=False)}"
        + (f" [formula: {c.formula}]" if c.formula else "")
        + (" [hidden]" if c.hidden else "")
        for c in row
    )


def is_number(cell: Cell) -> bool:
    """Whether the cell holds a finite number, which an error cell or boolean is not."""
    value = cell.value
    if cell.error is not None or isinstance(value, bool):
        return False
    if not isinstance(value, (int, float, Decimal)):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, ValueError):
        return False


def sheet_context(sheet: Sheet) -> str:
    opening = "\n".join(row_text(row) for row in sheet.rows[:8])[:3000]
    numeric_rows = [i for i, row in enumerate(sheet.rows) if any(map(is_number, row))]
    footnotes = (
        "\n".join(row_text(row) for row in sheet.rows[numeric_rows[-1] + 1 :])[:3000]
        if numeric_rows
        else ""
    )

    merged = ", ".join(sheet.merged)
    if len(merged) > MAX_MERGED_CHARS:
        merged = merged[:MAX_MERGED_CHARS].rsplit(", ", 1)[0] + f" ({len(sheet.merged)} spans)"
    return (
        f"Worksheet: {sheet.name}; full range: {sheet.cell_range}; hidden: {sheet.hidden}.\n"
        f"Opening rows (repeated context):\n{opening}\n"
        f"Merged spans: {merged}\n"
        f"Footnotes (repeated context):\n{footnotes}\nRows:\n"
    )


def chunks(
    sheets: list[Sheet],
    tables: dict[tuple[str, str], tuple[str, list[str], str, set[int]]] | None = None,
) -> list[dict]:
    """The workbook's search passages, given each table's context, its cells, heading and rows."""
    tables = tables or {}
    result: list[dict] = []
    total = 0
    for sheet in sheets:
        if (sheet.name, sheet.region) in tables:
            context, cells, heading, chosen = tables[(sheet.name, sheet.region)]
            found = [_context_chunk(sheet, context, cells)]
            for run in _runs(sheet.rows, chosen):
                found += _passages(sheet, run, heading + "\nRows:\n", "rows")
        else:
            found = _passages(sheet, sheet.rows, sheet_context(sheet), None)
        result += found
        total += sum(len(c["text"]) for c in found)
        if total > MAX_EVIDENCE_CHARS:
            raise invalid("The spreadsheet exceeds the evidence text limit.")
    if not result:
        raise invalid("The spreadsheet has no populated cells.")
    return result


def _runs(rows: list[list[Cell]], chosen: set[int]) -> list[list[list[Cell]]]:
    """The chosen rows in runs of consecutive rows, so each passage cites one cell range."""
    runs: list[list[list[Cell]]] = []
    last = None
    for row in rows:
        number = range_boundaries(row[0].coordinate)[1]
        if number not in chosen:
            continue
        if last is None or number != last + 1:
            runs.append([])
        runs[-1].append(row)
        last = number
    return runs


def _passages(sheet: Sheet, rows: list[list[Cell]], context: str, kind: str | None) -> list[dict]:
    """Rows in passages of about 3,000 characters, of `kind` or of the kind their cells show."""
    result: list[dict] = []
    pending: list[list[Cell]] = []
    size = 0
    for row in rows:
        text = row_text(row)
        if len(text) > 20_000:
            raise invalid("A spreadsheet row exceeds the 20,000-character evidence limit.")
        if pending and size + len(text) > 3000:
            result.append(_chunk(sheet, pending, context, kind))
            pending, size = [], 0
        pending.append(row)
        size += len(text)
    if pending:
        result.append(_chunk(sheet, pending, context, kind))
    return result


def _context_chunk(sheet: Sheet, text: str, cells: list[str]) -> dict:
    return {
        "text": text,
        "section": sheet.name,
        "page_start": sheet.page,
        "page_end": sheet.page,
        "worksheet": sheet.name,
        "cell_range": sheet.cell_range,
        # The title, header and note cells the passage quotes, which its citation names.
        "cells": cells or None,
        "kind": "table",
    }


def _chunk(sheet: Sheet, rows: list[list[Cell]], context: str, kind: str | None) -> dict:
    cells = [c for row in rows for c in row]
    bounds = [range_boundaries(c.coordinate) for c in cells]
    cell_range = (
        f"{get_column_letter(min(b[0] for b in bounds))}{min(b[1] for b in bounds)}:"
        f"{get_column_letter(max(b[2] for b in bounds))}{max(b[3] for b in bounds)}"
    )
    text = context + "\n".join(row_text(row) for row in rows)
    if len(text) > 24_000:
        raise invalid("A table excerpt exceeds the 24,000-character evidence limit.")
    return {
        "text": text,
        "section": sheet.name,
        "page_start": sheet.page,
        "page_end": sheet.page,
        "worksheet": sheet.name,
        "cell_range": cell_range,
        # Rows mostly of numbers are data, which extraction leaves to search and SQL.
        "kind": kind or ("rows" if sum(map(is_number, cells)) * 2 >= len(cells) else "text"),
    }
