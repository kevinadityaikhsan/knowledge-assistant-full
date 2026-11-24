"""Where a worksheet's table sits: header rows, label and value columns, group headings, notes.

The layout is read from cell positions and types alone; the model later confirms names, units,
total or group rows and header rows written as numbers (see `structure`).
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from decimal import Decimal

from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

from knowledge_assistant.documents.spreadsheets import Cell, Sheet

ADDRESS = re.compile(r"([A-Z]+)([0-9]+)")
# The share of the fullest data row's numeric columns a row must fill to be a data row.
DATA_ROW_SHARE = 0.25
# Mean characters of a label column's cells from which a table's rows read as text: free-text
# rules or descriptions beside their figures, which search by meaning finds as well as SQL.
TEXT_LABEL_CHARS = 40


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
    # The range a query's evidence cites: the table and the notes written below or beside it.
    source_range: str = ""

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
    """A finite number the sheet holds as one; error cells and booleans are not."""
    value = cell.value
    return (
        cell.error is None
        and isinstance(value, (int, float, Decimal))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _data_rows(numeric: set[tuple[int, int]], candidates: set[int]) -> list[int]:
    """The rows of the table's data: those with numbers in at least DATA_ROW_SHARE of the
    columns the fullest row fills, so a stray number below or beside the table is not data."""
    per_row = Counter(row for row, column in numeric if column in candidates)
    if not per_row:
        return []
    least = max(1, math.ceil(max(per_row.values()) * DATA_ROW_SHARE))
    return sorted(row for row, count in per_row.items() if count >= least)


def _bounds(keys: list[tuple[int, int]]) -> str:
    """The smallest range holding every (row, column) position."""
    rows, columns = [key[0] for key in keys], [key[1] for key in keys]
    return (
        f"{get_column_letter(min(columns))}{min(rows)}:{get_column_letter(max(columns))}{max(rows)}"
    )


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


def _header_rows(texted: set[tuple[int, int]], first: int, span: range) -> list[int]:
    """The rows above the data with text over the value columns, past any rows directly above
    the data without such text (blank, or headings in label columns); the next row without such
    text ends them, so a title set apart from the table is not a header."""

    def over_values(row: int) -> bool:
        return any((row, column) in texted for column in span)

    row = first - 1
    while row > 0 and not over_values(row):
        row -= 1
    rows = []
    while row > 0 and over_values(row):
        rows.insert(0, row)
        row -= 1
    return rows


def _label_columns(
    texted: set[tuple[int, int]], first: int, last: int, value_columns: list[int]
) -> list[int]:
    """Columns with text in the data rows that are not value columns. Left of the last value
    column any such column identifies rows; right of it, only one with text in at least half the
    data rows does, and the rest are notes."""
    counts: dict[int, int] = {}
    for row, column in texted:
        if first <= row <= last and column not in value_columns:
            counts[column] = counts.get(column, 0) + 1
    rows = last - first + 1
    return sorted(
        column
        for column, count in counts.items()
        if column < value_columns[-1] or count * 2 >= rows
    )


def _rows(
    grid: dict[tuple[int, int], Cell],
    origin: dict[tuple[int, int], tuple[int, int]],
    span: range,
    label_columns: list[int],
    values: dict[str, str],
) -> tuple[dict[int, dict[str, Cell]], dict[int, dict[str, str]]]:
    """The data rows' cells by column letter, and the rows holding only labels, which head the
    rows below them. A label merged down over several data rows applies to each of them."""
    value_columns = [column_index_from_string(letter) for letter in values]
    rows: dict[int, dict[str, Cell]] = {}
    headings: dict[int, dict[str, str]] = {}
    for row in span:
        cells = {
            get_column_letter(column): grid[(row, column)]
            for column in [*label_columns, *value_columns]
            if (row, column) in grid and grid[(row, column)].text.strip()
        }
        if not cells:
            continue
        if not any(letter in values for letter in cells):
            headings[row] = {letter: cell.text.strip() for letter, cell in cells.items()}
            continue
        for column in label_columns:
            held = grid.get(origin.get((row, column), (row, column)))
            if get_column_letter(column) not in cells and held and held.text.strip():
                cells[get_column_letter(column)] = held
        rows[row] = cells
    return rows, headings


def layout(sheet: Sheet) -> Layout | None:
    """The sheet's table, or None when no column holds mostly numbers."""
    grid = {position(cell): cell for row in sheet.rows for cell in row}
    numeric = {key for key, cell in grid.items() if is_number(cell)}
    counts: dict[int, int] = {}
    for _, column in numeric:
        counts[column] = counts.get(column, 0) + 1
    candidates = {column for column, count in counts.items() if count >= 2}
    data_rows = _data_rows(numeric, candidates)
    if not data_rows:
        return None
    first, last = data_rows[0], data_rows[-1]
    inside = Counter(column for row, column in numeric if first <= row <= last)
    texted = {key for key, cell in grid.items() if cell.text.strip()}
    words: dict[int, int] = {}
    for row, column in texted:
        if first <= row <= last and (row, column) not in numeric:
            words[column] = words.get(column, 0) + 1
    # A column of mostly numbers holds values; any other column with text in the data identifies
    # rows. Numeric codes count as values here, and the model's confirmation can relabel them.
    value_columns = sorted(c for c in candidates if inside[c] >= 2 and inside[c] >= words.get(c, 0))
    if not value_columns:
        return None
    first_value, last_value = value_columns[0], value_columns[-1]
    header_rows = _header_rows(texted, first, range(first_value, last_value + 1))
    label_columns = _label_columns(texted, first, last, value_columns)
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
    after_header = (header_rows[-1] if header_rows else first - 1) + 1
    rows, headings = _rows(grid, origin, range(after_header, last + 1), label_columns, values)
    kept = {*label_columns, *value_columns}
    noted = [
        key
        for key in sorted(texted)
        if key[0] > last or (key[0] >= first and key[1] > last_value and key[1] not in kept)
    ]
    # The table's top-left and bottom-right cells, with the notes, bound what its evidence cites.
    corners = [(header_rows[0] if header_rows else first, min(kept)), (last, max(kept))]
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
        notes=[grid[key].text.strip() for key in noted],
        source_range=_bounds([*noted, *corners]),
    )


def reads_as_text(found: Layout) -> bool:
    """Whether a label column holds running text rather than short names or codes."""
    for letter in found.labels:
        texts = [cells[letter].text.strip() for cells in found.rows.values() if letter in cells]
        if texts and sum(map(len, texts)) / len(texts) >= TEXT_LABEL_CHARS:
            return True
    return False


def promoted(found: Layout, rows: list[int]) -> Layout:
    """The layout with its first data rows read as header rows: rows that name the columns with
    numbers, such as years, which the cell types alone can't tell from data."""
    if not rows:
        return found

    def header(letter: str, current: str) -> str:
        texts = [found.rows[row][letter].text.strip() for row in rows if letter in found.rows[row]]
        return " / ".join(part for part in [current, *texts] if part)

    return replace(
        found,
        header_rows=sorted({*found.header_rows, *rows}),
        first_row=max(rows) + 1,
        labels={letter: header(letter, text) for letter, text in found.labels.items()},
        values={letter: header(letter, text) for letter, text in found.values.items()},
        rows={row: cells for row, cells in found.rows.items() if row not in rows},
        headings={row: cells for row, cells in found.headings.items() if row > max(rows)},
    )
