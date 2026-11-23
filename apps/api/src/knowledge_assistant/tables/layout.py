"""Where a worksheet's table sits: header rows, label and value columns, group headings, notes.

The layout is read from cell positions and types alone; the model later confirms names, units
and total or group rows (see `structure`).
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

from knowledge_assistant.documents.spreadsheets import Cell, Sheet

ADDRESS = re.compile(r"([A-Z]+)([0-9]+)")


@dataclass
class Layout:
    worksheet: str
    page: int
    title: list[str]
    header_rows: list[int]
    first_row: int
    last_row: int
    # Column letter to header text: labels identify rows, values hold the measures.
    labels: dict[str, str]
    values: dict[str, str]
    # Rows holding only labels, which head the rows below them, by row and column letter.
    headings: dict[int, dict[str, str]]
    rows: dict[int, dict[str, Cell]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def cell_range(self) -> str:
        letters = [*self.labels, *self.values]
        first = min(letters, key=column_index_from_string)
        last = max(letters, key=column_index_from_string)
        return f"{first}{min(self.header_rows or [self.first_row])}:{last}{self.last_row}"


def position(cell: Cell) -> tuple[int, int]:
    match = ADDRESS.fullmatch(cell.coordinate)
    return int(match[2]), column_index_from_string(match[1])


def is_number(cell: Cell) -> bool:
    return isinstance(cell.value, (int, float, Decimal)) and not isinstance(cell.value, bool)


def _merged_origin(sheet: Sheet) -> dict[tuple[int, int], tuple[int, int]]:
    """Each merged cell's position, mapped to the top-left cell that holds its text."""
    origin = {}
    for span in sheet.merged:
        left, top, right, bottom = range_boundaries(span)
        for row in range(top, bottom + 1):
            for column in range(left, right + 1):
                origin[(row, column)] = (top, left)
    return origin


def _header_path(
    grid: dict[tuple[int, int], Cell],
    origin: dict[tuple[int, int], tuple[int, int]],
    header_rows: list[int],
    column: int,
    first_value: int,
) -> str:
    """A value column's header: each header row's text from the top, where a heading over
    several columns (merged, or written once at its leftmost column) applies to each of them."""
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


def layout(sheet: Sheet) -> Layout | None:
    """The sheet's table, or None when no column holds two or more numbers."""
    grid = {position(cell): cell for row in sheet.rows for cell in row}
    numeric = [key for key, cell in grid.items() if is_number(cell)]
    counts: dict[int, int] = {}
    for _, column in numeric:
        counts[column] = counts.get(column, 0) + 1
    candidates = sorted(column for column, count in counts.items() if count >= 2)
    if not candidates:
        return None
    data_rows = sorted({row for row, column in numeric if column in candidates})
    first, last = data_rows[0], data_rows[-1]
    texted = {key for key, cell in grid.items() if cell.text.strip()}
    words: dict[int, int] = {}
    for row, column in texted:
        if first <= row <= last and (row, column) not in numeric:
            words[column] = words.get(column, 0) + 1
    # A column of mostly numbers holds values; any other column with text in the data identifies
    # rows. Numeric codes count as values here, and the model's confirmation can relabel them.
    value_columns = [column for column in candidates if counts[column] >= words.get(column, 0)]
    first_value, last_value = value_columns[0], value_columns[-1]
    header_rows = sorted(
        {row for row, column in texted if row < first and first_value <= column <= last_value}
    )
    label_columns = sorted(
        column
        for column in {c for row, c in texted if first <= row <= last}
        if column not in value_columns and column <= last_value
    )
    origin = _merged_origin(sheet)
    top = header_rows[0] if header_rows else first
    title = [grid[key].text.strip() for key in sorted(texted) if key[0] < top]
    labels = {
        get_column_letter(column): " / ".join(
            grid[(row, column)].text.strip() for row in header_rows if (row, column) in grid
        )
        for column in label_columns
    }
    values = {
        get_column_letter(column): _header_path(grid, origin, header_rows, column, first_value)
        for column in value_columns
    }
    rows: dict[int, dict[str, Cell]] = {}
    headings: dict[int, dict[str, str]] = {}
    after_header = (header_rows[-1] if header_rows else first - 1) + 1
    for row in range(after_header, last + 1):
        cells = {
            get_column_letter(column): grid[(row, column)]
            for column in [*label_columns, *value_columns]
            if (row, column) in grid and grid[(row, column)].text.strip()
        }
        if not cells:
            continue
        if any(letter in values for letter in cells):
            rows[row] = cells
        else:
            headings[row] = {letter: cell.text.strip() for letter, cell in cells.items()}
    notes = [
        grid[key].text.strip()
        for key in sorted(texted)
        if key[0] > last or (key[0] >= first and key[1] > last_value)
    ]
    return Layout(
        worksheet=sheet.name,
        page=sheet.page,
        title=title,
        header_rows=header_rows,
        first_row=after_header,
        last_row=last,
        labels=labels,
        values=values,
        headings=headings,
        rows=rows,
        notes=notes,
    )
