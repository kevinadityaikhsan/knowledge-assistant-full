"""Each page and worksheet cut into chunks, so every chunk cites one page or range of cells."""

import re
from typing import NamedTuple

from langchain_text_splitters import RecursiveCharacterTextSplitter

from knowledge_assistant.documents.spreadsheets import Cell, Sheet, invalid, is_number
from knowledge_assistant.tables.index import SearchInputs
from knowledge_assistant.tables.layout import bounds, box, merged_origin, position

# Characters past which a page or worksheet is cut, as each part can state a merged cell again.
CHUNK_SIZE = 8000
# Characters one worksheet row may hold, and all chunks of a workbook together.
MAX_ROW_CHARS = 20_000
MAX_WORKBOOK_CHARS = 8_000_000
SEPARATORS = ["\n# ", "\n## ", "\n### ", "\n\n", "\n", ". ", " ", ""]
HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
TABLE = re.compile(
    r"^(?P<header>[^\n|]*\|[^\n]*\n"
    r"[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(?:\|[ \t]*:?-{3,}:?[ \t]*)+\|?[ \t]*\n)"
    r"(?P<rows>(?:[^\n|]*\|[^\n]*(?:\n|$))+)",
    re.MULTILINE,
)

_splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    # Extraction reads each chunk with the one before it, so the cuts repeat no text.
    chunk_overlap=0,
    separators=SEPARATORS,
    add_start_index=True,
)


def _section(
    headings: list[tuple[int, str]], start: int, end: int, above: str | None
) -> str | None:
    """The heading over most of the text from `start` to `end`, the first one on a tie."""
    parts = [(0, above), *headings]
    ends = [position for position, _ in headings] + [end]
    lengths = [
        min(stop, end) - max(first, start) for (first, _), stop in zip(parts, ends, strict=True)
    ]
    return parts[lengths.index(max(lengths))][1]


def chunk_pages(pages: list[str]) -> list[dict]:
    """Returns [{"text", "page_start", "page_end", "section"}] with 1-based page numbers."""
    chunks = []
    section = None
    for number, page in enumerate(pages, start=1):
        headings = [(m.start(), m.group(1).strip()) for m in HEADING.finditer(page)]
        tables = list(TABLE.finditer(page))
        for piece in _splitter.create_documents([page]):
            text = piece.page_content
            start = piece.metadata["start_index"]
            lead = start + len(text) - len(text.lstrip())
            header = next((m["header"] for m in tables if m.start("rows") <= lead < m.end()), "")
            chunks.append(
                {
                    "text": (header + text).strip(),
                    "page_start": number,
                    "page_end": number,
                    "section": _section(headings, lead, start + len(text), section),
                }
            )
        if headings:
            section = headings[-1][1]
    return [chunk for chunk in chunks if chunk["text"]]


def _cell_text(cell: Cell | None) -> str:
    if cell is None:
        return ""
    formula = f" [formula: {cell.formula}]" if cell.formula else ""
    return " ".join(cell.text.split()) + formula + (" [hidden]" if cell.hidden else "")


class Row(NamedTuple):
    text: str
    cells: list[Cell]


def _rows(sheet: Sheet) -> dict[int, Row]:
    """Each row as a Markdown table row, a cell merged over several rows written in each."""
    grid = {position(cell): cell for row in sheet.rows for cell in row}
    numbers = [position(row[0])[0] for row in sheet.rows]
    columns = sorted({column for _, column in grid})
    origin = merged_origin(sheet, range(numbers[0], numbers[-1] + 1), set(columns))
    rows = {}
    for row, cells in zip(numbers, sheet.rows, strict=True):
        found = [origin.get((row, column), (row, column)) for column in columns]
        # A cell merged over several columns is written once, in the first of them.
        texts = [
            _cell_text(grid.get(at)) if at[1] == column else ""
            for at, column in zip(found, columns, strict=True)
        ]
        while len(texts) > 1 and not texts[-1]:
            texts.pop()
        rows[row] = Row(f"| {' | '.join(texts)} |", cells)
    return rows


def _header(sheet: Sheet, rows: dict[int, Row], row: int) -> list[str]:
    """The header row of the named table that a chunk starting at `row` continues."""
    # shortcut: other lists lose their column names past a cut, until specify() reads them too.
    for table in sheet.tables:
        _, _, top, bottom = box(table["cell_range"])
        if top < row <= bottom and top in rows:
            return [rows[top].text]
    return []


def _sheet_chunk(sheet: Sheet, text: str, cell_range: str, kind: str, cells: list[str]) -> dict:
    return {
        "text": text,
        "section": sheet.name,
        "page_start": sheet.page,
        "page_end": sheet.page,
        "worksheet": sheet.name,
        "cell_range": cell_range,
        # The title, header and note cells a table's chunk quotes, which its citation names.
        "cells": cells or None,
        "kind": kind,
    }


def _row_chunks(
    sheet: Sheet, rows: dict[int, Row], chosen: list[int], lead: str, kind: str | None
) -> list[dict]:
    """The chosen rows under `lead`, cut by size, as chunks of `kind` or the kind they show."""
    pieces: list[list[int]] = []
    size = 0
    for row in chosen:
        length = len(rows[row].text)
        if length > MAX_ROW_CHARS:
            raise invalid("A spreadsheet row exceeds the 20,000-character evidence limit.")
        if not pieces or size + length > CHUNK_SIZE:
            pieces.append([])
            size = 0
        pieces[-1].append(row)
        size += length
    result = []
    for piece in pieces:
        cells = [cell for row in piece for cell in rows[row].cells]
        # Rows mostly of numbers are data, which extraction leaves to search and SQL.
        shown = "rows" if sum(map(is_number, cells)) * 2 >= len(cells) else "text"
        # A table's rows stand under a lead that already names its columns.
        header = _header(sheet, rows, piece[0]) if kind is None else []
        text = "\n".join([lead, *header, *(rows[row].text for row in piece)])
        cell_range = bounds([position(cell) for cell in cells])
        result.append(_sheet_chunk(sheet, text, cell_range, kind or shown, []))
    return result


def _runs(rows: list[int]) -> list[list[int]]:
    """The rows in runs of consecutive ones, so each chunk cites one range of cells."""
    runs: list[list[int]] = []
    for row in rows:
        if not runs or row != runs[-1][-1] + 1:
            runs.append([])
        runs[-1].append(row)
    return runs


def chunk_sheets(
    sheets: list[Sheet],
    tables: dict[tuple[str, str], SearchInputs] | None = None,
) -> list[dict]:
    """The workbook's chunks, given what each table's passages are written from."""
    result: list[dict] = []
    total = 0
    for sheet in sheets:
        if not sheet.rows:
            continue
        rows = _rows(sheet)
        if table := (tables or {}).get((sheet.name, sheet.region)):
            own = _sheet_chunk(sheet, table.context, sheet.cell_range, "table", table.cells)
            found = [own | table.found_by]
            for run in _runs([row for row in rows if row in table.text_rows]):
                found += _row_chunks(sheet, rows, run, table.heading, "rows")
        else:
            lead = f"# {sheet.name}" + (" [hidden]" if sheet.hidden else "")
            found = _row_chunks(sheet, rows, list(rows), lead, None)
        result += found
        total += sum(len(chunk["text"]) for chunk in found)
        if total > MAX_WORKBOOK_CHARS:
            raise invalid("The spreadsheet exceeds the evidence text limit.")
    if not result:
        raise invalid("The spreadsheet has no populated cells.")
    return result
