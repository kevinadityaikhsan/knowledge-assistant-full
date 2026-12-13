"""A worksheet table's place: its headers, rows and headings, and the passages search reads."""

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

from knowledge_assistant.documents.spreadsheets import Cell, Sheet

if TYPE_CHECKING:
    from knowledge_assistant.tables.structure import Table

ADDRESS = re.compile(r"([A-Z]+)([0-9]+)")
# A row passage's heading stays short, so its rows decide its embedding.
HEADING_CHARS = 1000
# Characters of a table's search passage, two row groups' worth, however long its notes run.
CONTEXT_CHARS = 6000


@dataclass
class Layout:
    worksheet: str
    page: int
    title: list[str]
    header_rows: list[int]
    first_row: int
    last_row: int
    # Column letter to header text, where labels identify rows and values hold the measures.
    labels: dict[str, str]
    values: dict[str, str]
    # Rows holding only labels, which head the rows below them, by row and column letter.
    headings: dict[int, dict[str, str]]
    rows: dict[int, dict[str, Cell]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    # The addresses of the title and note cells, which the table's search passage quotes.
    title_cells: list[str] = field(default_factory=list)
    note_cells: list[str] = field(default_factory=list)
    # The range a query's evidence cites, covering the table and the notes beside it.
    source_range: str = ""
    # The rows and column letters the sheet hides.
    hidden_rows: frozenset[int] = frozenset()
    hidden_columns: frozenset[str] = frozenset()
    # The table region of its worksheet, empty when the worksheet holds one table.
    region: str = ""

    @property
    def cell_range(self) -> str:
        letters = [*self.labels, *self.values]
        first = min(letters, key=column_index_from_string)
        last = max(letters, key=column_index_from_string)
        return f"{first}{min(self.header_rows or [self.first_row])}:{last}{self.last_row}"


def position(cell: Cell) -> tuple[int, int]:
    match = ADDRESS.fullmatch(cell.coordinate)
    return int(match[2]), column_index_from_string(match[1])


def bounds(keys: list[tuple[int, int]]) -> str:
    """The smallest range holding every (row, column) position."""
    rows, columns = [key[0] for key in keys], [key[1] for key in keys]
    return (
        f"{get_column_letter(min(columns))}{min(rows)}:{get_column_letter(max(columns))}{max(rows)}"
    )


def box(cell_range: str) -> tuple[int, int, int, int]:
    """A range's left and right columns and top and bottom rows."""
    left, top, right, bottom = range_boundaries(cell_range)
    return left, right, top, bottom


def inside(key: tuple[int, int], cell_range: str) -> bool:
    left, right, top, bottom = box(cell_range)
    return top <= key[0] <= bottom and left <= key[1] <= right


def merged_origin(
    sheet: Sheet, rows: range, columns: set[int]
) -> dict[tuple[int, int], tuple[int, int]]:
    """Each merged position among the table's rows and columns, mapped to its text's cell."""
    origin = {}
    for span in sheet.merged:
        left, top, right, bottom = range_boundaries(span)
        inside = [column for column in columns if left <= column <= right]
        for row in range(max(top, rows.start), min(bottom + 1, rows.stop)):
            for column in inside:
                origin[(row, column)] = (top, left)
    return origin


def header_path(
    grid: dict[tuple[int, int], Cell],
    origin: dict[tuple[int, int], tuple[int, int]],
    header_rows: list[int],
    column: int,
    first_value: int,
) -> str:
    """A value column's header path, where a heading over several columns applies to each."""
    parts = []
    for depth, row in enumerate(header_rows):
        cell = grid.get(origin.get((row, column), (row, column)))
        if cell is None and depth < len(header_rows) - 1:
            # An upper heading names every column up to the next heading in its row.
            left = next(
                (c for c in range(column - 1, first_value - 1, -1) if (row, c) in grid), None
            )
            cell = grid.get((row, left)) if left else None
        if cell is not None and cell.text.strip() and cell.text.strip() not in parts:
            parts.append(cell.text.strip())
    return " / ".join(parts)


def table_rows(
    grid: dict[tuple[int, int], Cell],
    origin: dict[tuple[int, int], tuple[int, int]],
    span: range,
    label_columns: list[int],
    values: dict[str, str],
    columns: range,
) -> tuple[dict[int, dict[str, Cell]], dict[int, dict[str, str]]]:
    """The data rows' cells by column letter, and the rows without values as headings."""
    value_columns = [column_index_from_string(letter) for letter in values]
    rows: dict[int, dict[str, Cell]] = {}
    headings: dict[int, dict[str, str]] = {}
    for row in span:
        cells = {
            get_column_letter(column): grid[(row, column)]
            for column in [*label_columns, *value_columns]
            if (row, column) in grid and grid[(row, column)].text.strip()
        }
        if not any(letter in values for letter in cells):
            # A row of the table without values heads the rows below it, in whichever column.
            heading = {
                get_column_letter(column): grid[(row, column)].text.strip()
                for column in columns
                if (row, column) in grid and grid[(row, column)].text.strip()
            }
            if heading:
                headings[row] = heading
            continue
        for column in label_columns:
            held = grid.get(origin.get((row, column), (row, column)))
            if get_column_letter(column) not in cells and held and held.text.strip():
                cells[get_column_letter(column)] = held
        rows[row] = cells
    return rows, headings


def label_header(grid: dict, origin: dict, header_rows: list[int], column: int) -> str:
    cells = [grid.get(origin.get((row, column), (row, column))) for row in header_rows]
    return " / ".join(dict.fromkeys(c.text.strip() for c in cells if c and c.text.strip()))


def _lines(found: Layout) -> list[str]:
    columns = [header for header in [*found.labels.values(), *found.values.values()] if header]
    return [
        f"Worksheet: {found.worksheet}, table {found.source_range}.",
        *found.title,
        "Columns: " + " | ".join(columns),
    ]


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rsplit("\n", 1)[0]


def context(found: Layout) -> str:
    """The table's title, column headers and notes as one search passage, without its rows."""
    notes = [f"Note: {note}" for note in found.notes]
    return _cut("\n".join([*_lines(found), *notes]), CONTEXT_CHARS)


def context_cells(found: Layout) -> list[str]:
    """The cells the table's search passage reads: its title, its header rows and its notes."""
    # The header rows span the table's first to last column, as one block of the sheet.
    columns = [column_index_from_string(letter) for letter in [*found.labels, *found.values]]
    letters = [get_column_letter(column) for column in range(min(columns), max(columns) + 1)]
    headers = [f"{letter}{row}" for row in found.header_rows for letter in letters]
    return list(dict.fromkeys([*found.title_cells, *headers, *found.note_cells]))


def heading(found: Layout) -> str:
    """The table's worksheet, title and column headers, which head its row passages."""
    return _cut("\n".join(_lines(found)), HEADING_CHARS)


def text_rows(found: Layout, text: set[str]) -> set[int]:
    """Rows where each distinct value of a column of running text first appears, read once."""
    chosen: set[int] = set()
    for letter in found.labels.keys() & text:
        first: dict[str, int] = {}
        for row, cells in sorted(found.rows.items()):
            if value := (cells[letter].text.strip() if letter in cells else ""):
                first.setdefault(value, row)
        chosen |= set(first.values())
    return chosen


def search_inputs(table: "Table") -> tuple[str, list[str], str, set[int]]:
    """The table's search passage and cells, its row passages' heading and its text rows."""
    found = table.layout
    text = {column.letter for column in table.columns if column.type == "text"}
    return context(found), context_cells(found), heading(found), text_rows(found, text)
