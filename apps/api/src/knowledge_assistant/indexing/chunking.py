"""Each page and worksheet cut into chunks that cite their pages or range of cells."""

import copy
import html
from itertools import groupby
from typing import NamedTuple

from bs4 import BeautifulSoup
from bs4.element import Tag

from knowledge_assistant.documents.spreadsheets import Cell, Sheet, invalid, is_number
from knowledge_assistant.indexing.page_breaks import carried, taken
from knowledge_assistant.indexing.page_record import unmarked
from knowledge_assistant.shared.html import HEADINGS, blocks, printed, seen
from knowledge_assistant.shared.table_grid import laid_out, scope_of
from knowledge_assistant.tables.index import SearchInputs
from knowledge_assistant.tables.layout import bounds, box, merged_origin, position

# Seen characters past which a page or worksheet is cut, as each part can state a merged cell again.
CHUNK_SIZE = 8000
# Elements a passage is cut inside, each part in a copy of its element.
CONTAINERS = {"section", "header", "footer", "figure", "ul", "ol"}
# Characters one worksheet row may hold, and all chunks of a workbook together.
MAX_ROW_CHARS = 20_000
MAX_WORKBOOK_CHARS = 8_000_000


def _size(tag: Tag | None) -> int:
    return len(seen(str(tag))) if tag is not None else 0


def _empty(tag: Tag) -> Tag:
    """The element without its children, to hold a part of what it held."""
    found = copy.copy(tag)
    found.clear()
    return found


def _bands(table: Tag, rows: list[Tag]) -> list[list[Tag]]:
    """The rows in runs that no cell spans out of, so a cut between two runs splits no cell."""
    order = {id(line): n for n, line in enumerate(table.find_all("tr"))}
    reach: dict[int, int] = {}
    for cell in laid_out(table):
        reach[cell.rows.start] = max(reach.get(cell.rows.start, 0), cell.rows.stop)
    bands: list[list[Tag]] = []
    end = 0
    for line in rows:
        at = order[id(line)]
        if at >= end:
            bands.append([])
        bands[-1].append(line)
        end = max(end, reach.get(at, at + 1))
    return bands


def _titled(group: Tag) -> list[Tag]:
    """The rows of a row group that hold its title alone, which every part of the group repeats."""
    # A row that holds data too spans into the rows after it, so a copy would cover theirs.
    return [
        line
        for line in group.find_all("tr")
        if any(scope_of(cell) == "rowgroup" for cell in line.find_all("th")) and not line.find("td")
    ]


def _table_parts(table: Tag) -> list[Tag]:
    """A table too long for a passage in parts cut between rows, each with its caption and head."""
    caption, head = table.find("caption", recursive=False), table.find("thead", recursive=False)
    rows = [line for line in table.find_all("tr") if line.find_parent("thead") is None]
    fixed = _size(caption) + _size(head)
    parts: list[list[Tag]] = []
    used = fixed
    for band in _bands(table, rows):
        size = sum(map(_size, band))
        if parts and used + size > CHUNK_SIZE:
            parts.append([])
            used = fixed
        parts[-1:] = [[*(parts[-1] if parts else []), *band]]
        used += size
    found = []
    for part in parts:
        held = _empty(table)
        held.extend(copy.copy(tag) for tag in (caption, head) if tag is not None)
        for group, lines in groupby(part, key=lambda line: line.parent):
            lines = list(lines)
            box = held if group is table else _empty(group)
            titles = [] if group is table else [t for t in _titled(group) if t not in lines]
            box.extend(copy.copy(line) for line in titles + lines)
            if box is not held:
                held.append(box)
        found.append(held)
    return found


def _pieces(tag: Tag) -> list[Tag]:
    """The element whole where it fits a passage, else its parts, each in a copy of its element."""
    if _size(tag) <= CHUNK_SIZE:
        return [tag]
    if tag.name == "table":
        return _table_parts(tag)
    if tag.name not in CONTAINERS:
        return [tag]
    boxes: list[Tag] = []
    for part in (
        piece for child in tag.find_all(True, recursive=False) for piece in _pieces(child)
    ):
        if not boxes or _size(boxes[-1]) + _size(part) + 1 > CHUNK_SIZE:
            boxes.append(_empty(tag))
        boxes[-1].append(copy.copy(part))
    return boxes


def _packed(pieces: list[Tag]) -> list[list[Tag]]:
    """The pieces in passages as full as their seen text allows, one line between two pieces."""
    found: list[list[Tag]] = []
    used = 0
    for piece in pieces:
        size = _size(piece)
        if not found or used + size + 1 > CHUNK_SIZE:
            found.append([])
            used = -1
        found[-1].append(piece)
        used += size + 1
    return found


def _named(text: str, above: str | None) -> tuple[str | None, str | None]:
    """The heading over most of the passage's text, the first on a tie, and its last heading."""
    weight: dict[str | None, int] = {}
    current = above
    for _, tag in blocks(text):
        if tag.name in HEADINGS:
            current = printed(str(tag))
        weight[current] = weight.get(current, 0) + len(printed(str(tag)))
    return max(weight, key=weight.__getitem__, default=above), current


def _cut(text: str) -> list[str]:
    """The text whole where it fits a passage, else in passages of whole blocks."""
    soup = BeautifulSoup(text, "html.parser")
    if _size(soup) <= CHUNK_SIZE:
        return [text] if text.strip() else []
    pieces = [piece for tag in soup.find_all(True, recursive=False) for piece in _pieces(tag)]
    return ["\n".join(map(str, group)) for group in _packed(pieces)]


def chunk_pages(pages: list[str], joined: dict[int, str]) -> list[dict]:
    """The pages as passages of whole blocks, each piece a joined page break cuts whole in one."""
    chunks = []
    section = None
    for number, page in enumerate(carried(pages, joined), start=1):
        for piece in _cut(page):
            part, took, moved = taken(piece)
            text, unconfirmed = unmarked(part)
            name, section = _named(text, section)
            shown = seen(text)
            if shown:
                chunks.append(
                    {
                        "text": text,
                        "seen": shown,
                        "page_start": number,
                        "page_end": number + took,
                        "section": name,
                        "unconfirmed": unconfirmed,
                        "carried": moved,
                    }
                )
    return chunks


def _cell_text(cell: Cell | None) -> str:
    if cell is None:
        return ""
    formula = f" [formula: {cell.formula}]" if cell.formula else ""
    # A cell prints each of its lines, which its row writes apart as a page's table does.
    lines = filter(None, (" ".join(line.split()) for line in cell.text.splitlines()))
    return "\n".join(lines) + formula + (" [hidden]" if cell.hidden else "")


class Written(NamedTuple):
    """A cell as its row writes it: the sheet columns and rows it covers, and its words."""

    columns: tuple[int, ...]
    down: int
    text: str
    # "col" for a title of the columns below it, "row" for one of the row beside it, else a value.
    scope: str


class Row(NamedTuple):
    written: list[Written]
    seen: str
    cells: list[Cell]


def _draw(row: Row, columns: list[int]) -> str:
    """The row over these columns, a cell crossing their edge written over what it covers there."""
    shown, parts = set(columns), []
    for cell in row.written:
        covered = sum(column in shown for column in cell.columns)
        if not covered:
            continue
        name = "th" if cell.scope else "td"
        spans = (f' colspan="{covered}"' if covered > 1 else "") + (
            f' rowspan="{cell.down}"' if cell.down > 1 else ""
        )
        scope = f' scope="{cell.scope}"' if cell.scope else ""
        text = "<br/>".join(html.escape(line, quote=False) for line in cell.text.split("\n"))
        parts.append(f"<{name}{spans}{scope}>{text}</{name}>")
    return f"<tr>{''.join(parts)}</tr>"


def _rows(sheet: Sheet, heads: set[int], labels: set[int]) -> dict[int, Row]:
    """Each row's cells, a title merged down the header rows once, a value merged down in each."""
    grid = {position(cell): cell for row in sheet.rows for cell in row}
    numbers = [position(row[0])[0] for row in sheet.rows]
    columns = sorted({column for _, column in grid})
    origin = merged_origin(sheet, range(numbers[0], numbers[-1] + 1), set(columns))
    rows = {}
    for row, cells in zip(numbers, sheet.rows, strict=True):
        written: list[Written] = []
        previous = None
        for column in columns:
            at = origin.get((row, column), (row, column))
            spread, previous = at == previous, at
            scope = "col" if row in heads else "row" if column in labels else ""
            if row in heads and at[0] != row:
                continue
            if written and spread:
                written[-1] = written[-1]._replace(columns=(*written[-1].columns, column))
                continue
            down = 1
            while row in heads and row + down in heads and origin.get((row + down, column)) == at:
                down += 1
            text = _cell_text(grid.get(at)) if at[1] == column else ""
            written.append(Written((column,), down, text, scope))
        while len(written) > 1 and not written[-1].text:
            written.pop()
        rows[row] = Row(written, "\t".join(" ".join(cell.text.split()) for cell in written), cells)
    return rows


def _column_bands(
    lines: list[Row], fixed: set[int], within: list[int] | None = None
) -> list[list[int]]:
    """The rows' columns, or those `within`, in bands within a passage, each with the fixed ones."""
    size: dict[int, int] = {}
    for line in lines:
        for cell in line.written:
            size[cell.columns[0]] = size.get(cell.columns[0], 0) + len(cell.text) + 1
    written = {column for line in lines for cell in line.written for column in cell.columns}
    columns = sorted(written & set(within) if within else written)
    # Only rows wider than a passage are cut by columns.
    if sum(size.get(column, 0) for column in columns) <= CHUNK_SIZE:
        return [columns]
    held = [column for column in columns if column in fixed]
    base = sum(size.get(column, 0) for column in held)
    bands: list[list[int]] = [[]]
    used = base
    for column in (column for column in columns if column not in fixed):
        if bands[-1] and used + size.get(column, 0) > CHUNK_SIZE:
            bands.append([])
            used = base
        bands[-1].append(column)
        used += size.get(column, 0)
    return [sorted([*held, *band]) for band in bands]


def _table(heads: list[Row], body: list[Row], columns: list[int]) -> str:
    head = "".join(_draw(row, columns) for row in heads)
    lines = [f"<table>{f'<thead>{head}</thead>' if head else ''}"]
    return (
        "\n".join([*lines, *(_draw(row, columns) for row in body), "</table>"])
        if body
        else (f"{lines[0]}</table>")
    )


def _header(sheet: Sheet, rows: dict[int, Row], row: int) -> list[Row]:
    """The header row of the declared list that a chunk starting at `row` continues."""
    # shortcut: an undeclared list loses its titles past a cut, until a model names its header row.
    for found in sheet.lists:
        _, _, top, bottom = box(found)
        if top < row <= bottom and top in rows:
            return [rows[top]]
    return []


def _sheet_chunk(sheet: Sheet, text: str, cell_range: str, kind: str, cells: list[str]) -> dict:
    return {
        "text": text,
        "seen": seen(text),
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
    sheet: Sheet,
    rows: dict[int, Row],
    chosen: list[int],
    lead: str,
    kind: str | None,
    table: SearchInputs | None = None,
) -> list[dict]:
    """The chosen rows under `lead` and their titles, cut by size, as chunks of `kind` or theirs."""
    # Each piece is read under its header rows, so they take their room in it.
    titled = table.header_rows if table else [box(found)[2] for found in sheet.lists]
    room = CHUNK_SIZE - max((len(rows[row].seen) + 1 for row in titled if row in rows), default=0)
    pieces: list[list[int]] = []
    size = 0
    for row in chosen:
        length = len(rows[row].seen) + 1
        if length > MAX_ROW_CHARS:
            raise invalid("A spreadsheet row exceeds the 20,000-character evidence limit.")
        if not pieces or size + length > room:
            pieces.append([])
            size = 0
        pieces[-1].append(row)
        size += length
    result = []
    for piece in pieces:
        heads = (
            [rows[r] for r in table.header_rows if r in rows and r not in piece]
            if table
            else _header(sheet, rows, piece[0])
        )
        cells = [cell for row in piece for cell in rows[row].cells]
        # A named table's top row heads the piece it opens.
        if not heads and piece[0] in titled and len(piece) > 1:
            heads, piece = [rows[piece[0]]], piece[1:]
        body = [rows[row] for row in piece]
        # Rows mostly of numbers are data, which extraction leaves to search and SQL.
        shown = "rows" if sum(map(is_number, cells)) * 2 >= len(cells) else "text"
        fixed, within = (table.labels, table.columns) if table else (set(), None)
        for band in _column_bands([*heads, *body], fixed, within):
            held = [cell for cell in cells if position(cell)[1] in band] or cells
            text = "\n".join([lead, _table(heads, body, band)])
            cell_range = bounds([position(cell) for cell in held])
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


def _table_chunks(sheet: Sheet, table: SearchInputs) -> list[dict]:
    """A specified table's own passages, its title, header rows and notes, and its row passages."""
    rows = _rows(sheet, set(table.header_rows), table.labels)
    heads = [rows[row] for row in table.header_rows if row in rows]
    # A header wider than a passage is written in bands, each with the row labels' titles.
    bands = _column_bands(heads, table.labels, table.columns) if heads else []
    titles = [_table(heads, [], band) for band in bands]
    context = "\n".join(filter(None, [table.lead, *titles, table.notes]))
    found = [
        _sheet_chunk(sheet, text, sheet.cell_range, "table", table.cells) | table.found_by
        for text in _cut(context)
    ]
    for run in _runs([row for row in rows if row in table.text_rows]):
        found += _row_chunks(sheet, rows, run, table.heading, "rows", table)
    return found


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
        if table := (tables or {}).get((sheet.name, sheet.region)):
            found = _table_chunks(sheet, table)
        else:
            # A declared list's top row names its columns, so its cells are titles.
            named = {box(found)[2] for found in sheet.lists}
            rows = _rows(sheet, named, set())
            lead = f"<h1>{html.escape(sheet.name + (' [hidden]' if sheet.hidden else ''))}</h1>"
            found = _row_chunks(sheet, rows, list(rows), lead, None)
        result += found
        total += sum(len(chunk["seen"]) for chunk in found)
        if total > MAX_WORKBOOK_CHARS:
            raise invalid("The spreadsheet exceeds the evidence text limit.")
    if not result:
        raise invalid("The spreadsheet has no populated cells.")
    return result
