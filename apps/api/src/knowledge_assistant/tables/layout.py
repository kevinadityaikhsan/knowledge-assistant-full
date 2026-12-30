"""A worksheet table's place: its headers, rows and headings, and the text search reads."""

import html
import os
import re
from dataclasses import dataclass, field
from itertools import accumulate

from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

from knowledge_assistant.documents.spreadsheets import Cell, Sheet

ADDRESS = re.compile(r"([A-Z]+)([0-9]+)")
# A row passage's heading stays short, so its rows decide its embedding.
HEADING_CHARS = 1000
# A note's mark as a text carries it: a bracketed number or note, or a run of letters or signs.
MARK = re.compile(r"\([^()]*\)|\[[^\]]*\]|[^\s()\[\],;:.]+")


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
        if cell is not None and cell.text and cell.text not in parts:
            parts.append(cell.text)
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
            if (row, column) in grid and grid[(row, column)].text
        }
        if not any(letter in values for letter in cells):
            # A row of the table without values heads the rows below it, in whichever column.
            heading = {
                get_column_letter(column): grid[(row, column)].text
                for column in columns
                if (row, column) in grid and grid[(row, column)].text
            }
            if heading:
                headings[row] = heading
            continue
        for column in label_columns:
            held = grid.get(origin.get((row, column), (row, column)))
            if get_column_letter(column) not in cells and held and held.text:
                cells[get_column_letter(column)] = held
        rows[row] = cells
    return rows, headings


def label_header(grid: dict, origin: dict, header_rows: list[int], column: int) -> str:
    cells = [grid.get(origin.get((row, column), (row, column))) for row in header_rows]
    return " / ".join(dict.fromkeys(c.text for c in cells if c and c.text))


def _lead(found: Layout) -> list[str]:
    titles = (f"<p>{html.escape(line, quote=False)}</p>" for line in found.title)
    return [f"<h1>{html.escape(found.worksheet, quote=False)}</h1>", *titles]


def lead(found: Layout) -> str:
    """The table's worksheet and title, which open its own passage."""
    return "\n".join(_lead(found))


def _carried(text: str, plain: str) -> list[str]:
    """The marks a text carries that its plain form leaves out."""
    start = len(os.path.commonprefix([text, plain]))
    end = len(os.path.commonprefix([text[start:][::-1], plain[start:][::-1]]))
    return MARK.findall(text[start : len(text) - end])


def _opens(note: str, mark: str) -> bool:
    """Whether a note opens with a mark as a whole, also without its brackets, as P for (P)."""
    opening = note.lstrip()
    return any(
        opening.startswith(form) and not opening[len(form) : len(form) + 1].isalnum()
        for form in {mark, mark.strip("()[]")} - {""}
    )


def _note(note: str, marks: dict[str, tuple[str, str]]) -> str:
    """A note line naming the headings and labels its mark ends, which the passage leaves out."""
    named = dict.fromkeys(
        plain
        for text, (plain, _) in marks.items()
        if any(_opens(note, mark) for mark in _carried(text, plain))
    )
    return (
        f"Note on {', '.join(f'"{plain}"' for plain in named)}: {note}"
        if named
        else f"Note: {note}"
    )


def notes(found: Layout, marks: dict[str, tuple[str, str]]) -> str:
    """The table's notes, each naming the headings and labels its mark ends."""
    written = (html.escape(_note(note, marks), quote=False) for note in found.notes)
    return "\n".join(f"<p>{note}</p>" for note in written)


def context_cells(found: Layout) -> list[str]:
    """The cells the table's own passages read: its title, its header rows and its notes."""
    # The header rows span the table's first to last column, as one block of the sheet.
    columns = [column_index_from_string(letter) for letter in [*found.labels, *found.values]]
    letters = [get_column_letter(column) for column in range(min(columns), max(columns) + 1)]
    headers = [f"{letter}{row}" for row in found.header_rows for letter in letters]
    return list(dict.fromkeys([*found.title_cells, *headers, *found.note_cells]))


def heading(found: Layout) -> str:
    """The table's worksheet and the title lines that fit, over its row passages."""
    lines = _lead(found)
    ends = accumulate(len(line) + 1 for line in lines)
    # The worksheet's name always stands, as a row passage is found by its table.
    fitting = zip(lines, ends, strict=True)
    return "\n".join(line for n, (line, end) in enumerate(fitting) if not n or end <= HEADING_CHARS)


def text_rows(found: Layout, letters: set[str]) -> set[int]:
    """Rows where each distinct value of the named label columns first appears, read once."""
    chosen: set[int] = set()
    for letter in found.labels.keys() & letters:
        first: dict[str, int] = {}
        for row, cells in sorted(found.rows.items()):
            if value := (cells[letter].text if letter in cells else ""):
                first.setdefault(value, row)
        chosen |= set(first.values())
    return chosen
