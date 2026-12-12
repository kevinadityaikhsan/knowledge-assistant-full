"""Where a worksheet's table sits, read from cell positions and types alone."""

import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace

from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

from knowledge_assistant.documents import notation
from knowledge_assistant.documents.spreadsheets import Cell, Sheet, is_number

ADDRESS = re.compile(r"([A-Z]+)([0-9]+)")
# The share of a typical row's numbers, the most common count per row, a data row must hold.
DATA_ROW_SHARE = 0.25
# Mean characters of a label column's distinct values from which it holds text rather than names.
TEXT_LABEL_CHARS = 40
# A row passage's heading stays short, so its rows decide its embedding.
HEADING_CHARS = 1000
# Rows between a table's header and its data, such as headings, beyond which text is a title.
MAX_HEADER_GAP = 10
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


def _candidates(numeric: set[tuple[int, int]], worded: set[tuple[int, int]]) -> set[int]:
    """Columns with two numbers or more and at least as many numbers as words."""
    numbers = Counter(column for _, column in numeric)
    words = Counter(column for _, column in worded)
    return {c for c, count in numbers.items() if count >= 2 and count >= words[c]}


def _by_column(keys: set[tuple[int, int]]) -> dict[int, list[int]]:
    """The rows of each column among the positions, so a pass reads only the columns it keeps."""
    columns: dict[int, list[int]] = {}
    for row, column in keys:
        columns.setdefault(column, []).append(row)
    return columns


def _data_rows(
    numbers: dict[int, list[int]],
    marks: dict[int, list[int]],
    populated: set[int],
    candidates: list[int],
) -> list[int]:
    """The rows with a number filling DATA_ROW_SHARE of a typical row, then total rows below."""
    per_row = Counter(row for column in candidates for row in numbers.get(column, ()))
    if not per_row:
        return []
    # A mark such as [x] fills a value's place in its row, though a row of marks alone is no data.
    filled = per_row + Counter(row for column in candidates for row in marks.get(column, ()))
    counts = Counter(filled[row] for row in per_row)
    typical = max(counts, key=lambda count: (counts[count], count))
    least = max(1, math.ceil(typical * DATA_ROW_SHARE))
    rows = sorted(row for row in per_row if filled[row] >= least)
    below = rows[-1] + 1
    while below in populated and per_row[below]:
        rows.append(below)
        below += 1
    return rows


def _value_columns(
    numbers: dict[int, list[int]],
    words: dict[int, list[int]],
    columns: list[int],
    first: int,
    last: int,
) -> list[int]:
    """The columns holding two numbers or more in the data rows and no more words than numbers."""
    kept = []
    for column in columns:
        inside = sum(first <= row <= last for row in numbers.get(column, ()))
        if inside >= 2 and inside >= sum(first <= row <= last for row in words.get(column, ())):
            kept.append(column)
    return kept


def _address(key: tuple[int, int]) -> str:
    return f"{get_column_letter(key[1])}{key[0]}"


def _bounds(keys: list[tuple[int, int]]) -> str:
    """The smallest range holding every (row, column) position."""
    rows, columns = [key[0] for key in keys], [key[1] for key in keys]
    return (
        f"{get_column_letter(min(columns))}{min(rows)}:{get_column_letter(max(columns))}{max(rows)}"
    )


def _merged_origin(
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


def _header_path(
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


def _merged_text(sheet: Sheet, texted: set, first: int, span: range) -> set[tuple[int, int]]:
    """The positions over the value columns that a merged heading above the data covers."""
    covered = set()
    for merged in sheet.merged:
        left, top, right, bottom = range_boundaries(merged)
        if top >= first or (top, left) not in texted:
            continue
        columns = range(max(left, span.start), min(right + 1, span.stop))
        for row in range(top, min(bottom + 1, first)):
            covered.update((row, column) for column in columns)
    return covered


def _header_rows(worded: set[tuple[int, int]], first: int, span: range) -> list[int]:
    """The contiguous rows with words over the value columns, ending just above the data."""
    above = sorted({row for row, column in worded if row < first and column in span}, reverse=True)
    if not above or above[0] < first - 1 - MAX_HEADER_GAP:
        return []
    rows = []
    for row in above:
        if rows and row != rows[0] - 1:
            break
        rows.insert(0, row)
    return rows


def _label_columns(
    texted: set[tuple[int, int]], first: int, last: int, value_columns: list[int]
) -> list[int]:
    """Text columns left of the values, and those right of them filling half the rows."""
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
    """The data rows' cells by column letter, and the label-only heading rows."""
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


def _label_header(grid: dict, origin: dict, header_rows: list[int], column: int) -> str:
    cells = [grid.get(origin.get((row, column), (row, column))) for row in header_rows]
    return " / ".join(dict.fromkeys(c.text.strip() for c in cells if c and c.text.strip()))


def _spacer_cells(
    grid: dict, origin: dict, header_rows: list[int], columns: list[int], span: range
) -> set[tuple[int, int]]:
    """The cells of value columns that hold only zeros under no header of their own."""
    found: set[tuple[int, int]] = set()
    for column in columns if header_rows else []:
        keys = {(row, column) for row in span if (row, column) in grid}
        zeros = all(is_number(grid[key]) and not grid[key].value for key in keys)
        if zeros and not _label_header(grid, origin, header_rows, column):
            found |= keys
    return found


def layout(sheet: Sheet) -> Layout | None:
    """The sheet's table, or None when no column holds mostly numbers."""
    grid = {position(cell): cell for row in sheet.rows for cell in row}
    numeric = {key for key, cell in grid.items() if is_number(cell)}
    texted = {key for key, cell in grid.items() if cell.text.strip()}
    marked = {key for key in texted - numeric if notation.missing(grid[key].text)}
    value_columns = sorted(_candidates(numeric, texted - numeric - marked))
    numbers, words = _by_column(numeric), _by_column(texted - numeric - marked)
    marks = _by_column(marked)
    populated = {row for row, _ in grid}
    # Columns that read as text within the data rows leave until the data rows hold steady.
    while True:
        data_rows = _data_rows(numbers, marks, populated, value_columns)
        if not data_rows:
            return None
        first, last = data_rows[0], data_rows[-1]
        kept = _value_columns(numbers, words, value_columns, first, last)
        if kept == value_columns:
            break
        value_columns = kept
    first_value, last_value = value_columns[0], value_columns[-1]
    span = range(first_value, last_value + 1)
    # Words head the value columns, merged ones starting left of them too, and numbers are data.
    worded = (texted - numeric) | _merged_text(sheet, texted, first, span)
    header_rows = _header_rows(worded, first, span)
    after_header = (header_rows[-1] if header_rows else first - 1) + 1
    label_columns = _label_columns(texted, after_header, last, value_columns)
    # Numbers that no header or label names measure nothing a reader could identify.
    if not header_rows and not label_columns:
        return None
    top = header_rows[0] if header_rows else first
    # Without header rows, a label column's name is read from the row just above the table.
    origin_top = top if header_rows else max(1, top - 1)
    origin = _merged_origin(sheet, range(origin_top, last + 1), {*label_columns, *value_columns})
    table_rows = range(after_header, last + 1)
    if spacers := _spacer_cells(grid, origin, header_rows, value_columns, table_rows):
        cells = [[c for c in row if position(c) not in spacers] for row in sheet.rows]
        return layout(replace(sheet, rows=cells))
    title = [grid[key].text.strip() for key in sorted(texted) if key[0] < top]
    # A label column without a header row takes the name written just above the table.
    labels = {
        get_column_letter(column): _label_header(grid, origin, header_rows or [top - 1], column)
        for column in label_columns
    }
    values = {
        get_column_letter(column): _header_path(grid, origin, header_rows, column, first_value)
        for column in value_columns
    }
    rows, headings = _rows(grid, origin, table_rows, label_columns, values)
    kept = {*label_columns, *value_columns}
    outside = [
        key
        for key in sorted(texted)
        if key[0] > last or (key[0] >= first and key[1] > last_value and key[1] not in kept)
    ]
    # A row of notes without words, such as a stray zero, says nothing about the table.
    worded = {row for row, column in outside if (row, column) not in numeric}
    noted = [key for key in outside if key[0] in worded]
    lines: dict[int, list[str]] = {}
    for row, column in noted:
        lines.setdefault(row, []).append(grid[(row, column)].text.strip())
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
        notes=[" | ".join(lines[row]) for row in sorted(lines)],
        title_cells=[_address(key) for key in sorted(texted) if key[0] < top],
        note_cells=[_address(key) for key in noted],
        source_range=_bounds([*noted, *corners]),
        hidden_rows=frozenset(sheet.hidden_rows),
        hidden_columns=frozenset(get_column_letter(column) for column in sheet.hidden_columns),
        region=sheet.region,
    )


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


def text_rows(found: Layout) -> set[int]:
    """Rows where each distinct value of a text column first appears, so search reads it once."""
    chosen: set[int] = set()
    for letter in found.labels:
        first: dict[str, int] = {}
        for row, cells in sorted(found.rows.items()):
            if text := (cells[letter].text.strip() if letter in cells else ""):
                first.setdefault(text, row)
        if first and sum(map(len, first)) / len(first) >= TEXT_LABEL_CHARS:
            chosen |= set(first.values())
    return chosen


def search_inputs(found: Layout) -> tuple[str, list[str], str, set[int]]:
    """The table's search passage and its cells, its row passages' heading and the rows searched."""
    return context(found), context_cells(found), heading(found), text_rows(found)


def promoted(found: Layout, rows: list[int]) -> Layout:
    """The layout with its first data rows read as header rows, such as years written as numbers."""
    if not rows:
        return found
    order = sorted(found.values, key=column_index_from_string)

    def text(row: int, letter: str) -> str:
        cell = found.rows[row].get(letter)
        return cell.text.strip() if cell else ""

    def value_header(letter: str) -> str:
        parts = [found.values[letter]]
        for depth, row in enumerate(rows):
            shown = text(row, letter)
            if not shown and depth < len(rows) - 1:
                # An upper header row names every column up to the next heading in its row.
                before = order[: order.index(letter)]
                shown = next((t for t in map(lambda x: text(row, x), reversed(before)) if t), "")
            parts.append(shown)
        return " / ".join(dict.fromkeys(part for part in parts if part))

    def label_header(letter: str) -> str:
        above = [cells.get(letter, "") for row, cells in found.headings.items() if row < max(rows)]
        parts = [found.labels[letter], *above, *(text(row, letter) for row in rows)]
        return " / ".join(dict.fromkeys(part for part in parts if part))

    return replace(
        found,
        header_rows=sorted({*found.header_rows, *rows}),
        first_row=max(rows) + 1,
        labels={letter: label_header(letter) for letter in found.labels},
        values={letter: value_header(letter) for letter in found.values},
        rows={row: cells for row, cells in found.rows.items() if row not in rows},
        headings={row: cells for row, cells in found.headings.items() if row > max(rows)},
    )
