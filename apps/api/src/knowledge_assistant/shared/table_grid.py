"""An HTML table's cells as the HTML standard's table model places them, with their headers."""

import re
from typing import NamedTuple

from bs4.element import Tag

from knowledge_assistant.shared.html import printed

SCOPES = {"col", "colgroup", "row", "rowgroup"}
GROUPS = {"thead", "tbody", "tfoot"}
# HTML matches a keyword ASCII case-insensitively, lowering A to Z alone.
ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
# The standard's rules for parsing a non-negative integer: spaces, a sign, then ASCII digits.
INTEGER = re.compile(r"[\t\n\f\r ]*([+-]?)([0-9]+)")
# The largest spans the standard's table model takes, which bound what a cell states.
MOST_COLUMNS = 1000
MOST_ROWS = 65534


class Cell(NamedTuple):
    tag: Tag
    rows: range
    columns: range

    @property
    def text(self) -> str:
        return " ".join(self.tag.get_text(" ").split())


def span(stated: str | None) -> int | None:
    """A span attribute's value by the standard's rules for parsing non-negative integers."""
    found = INTEGER.match(stated or "")
    if found is None or (found[1] == "-" and int(found[2])):
        return None
    return int(found[2])


def _spans(tag: Tag) -> tuple[int, int]:
    """The columns and rows the cell spans as the standard reads them, 0 rows growing downward."""
    columns = span(tag.get("colspan"))
    rows = span(tag.get("rowspan"))
    return min(columns or 1, MOST_COLUMNS), min(1 if rows is None else rows, MOST_ROWS)


def row_group(tag: Tag) -> Tag | None:
    """The head, body or foot that holds a cell's row, none for a row the table holds directly."""
    group = tag.parent.parent if tag.parent is not None else None
    return group if group is not None and group.name in GROUPS else None


def _groups(table: Tag) -> list[list[Tag]]:
    """The table's own rows by row group, a run of rows it holds directly as one, feet last."""
    found: list[list[Tag]] = []
    feet: list[list[Tag]] = []
    loose = False
    for child in table.find_all(True, recursive=False):
        if child.name in GROUPS:
            # The standard forms a table's foot after every other row group.
            (feet if child.name == "tfoot" else found).append(child.find_all("tr", recursive=False))
            loose = False
        elif child.name == "tr":
            if not loose:
                found.append([])
            found[-1].append(child)
            loose = True
    return found + feet


class Formed(NamedTuple):
    """A table's cells as the standard forms it, its model errors, and whether a slot is empty."""

    cells: list[Cell]
    errors: bool
    holes: bool


class _Forming:
    """The HTML standard's algorithm for forming a table (4.9.12.1), on its rows and cells."""

    def __init__(self) -> None:
        self.slots: dict[tuple[int, int], int] = {}
        self.placed: list[list] = []
        self.width = self.height = self.current = 0
        self.overlap = False

    def cover(self, at: int, top: int, rows: int) -> None:
        """Gives the cell the slots of its columns in these rows, two cells in a slot an error."""
        left, columns = self.placed[at][2], self.placed[at][4]
        for y in range(top, top + rows):
            for x in range(left, left + columns):
                self.overlap |= self.slots.setdefault((x, y), at) != at

    def grow(self, growing: list[int]) -> None:
        for at in growing:
            self.placed[at][3] = self.current - self.placed[at][1] + 1
            self.cover(at, self.current, 1)

    def row(self, line: Tag, growing: list[int]) -> None:
        self.height = max(self.height, self.current + 1)
        self.grow(growing)
        x = 0
        for tag in line.find_all(["td", "th"], recursive=False):
            while x < self.width and (x, self.current) in self.slots:
                x += 1
            columns, rows = _spans(tag)
            if rows == 0:
                growing.append(len(self.placed))
            rows = max(rows, 1)
            self.width = max(self.width, x + columns)
            self.height = max(self.height, self.current + rows)
            self.placed.append([tag, self.current, x, rows, columns])
            self.cover(len(self.placed) - 1, self.current, rows)
            x += columns
        self.current += 1

    def group(self, rows: list[Tag]) -> None:
        growing: list[int] = []
        for line in rows:
            self.row(line, growing)
        # A row group ends with the rows its cells' spans add, which its growing cells reach too.
        while self.current < self.height:
            self.grow(growing)
            self.current += 1


def formed(table: Tag) -> Formed:
    """The table's cells in reading order as the HTML standard places them, and its faults."""
    forming = _Forming()
    for rows in _groups(table):
        forming.group(rows)
    cells = [Cell(tag, range(top, top + rows), range(left, left + columns))
             for tag, top, left, rows, columns in forming.placed]  # fmt: skip
    # A row or column where no cell starts is a model error of the standard's own.
    empty = {cell.rows.start for cell in cells} != set(range(forming.height)) or {
        cell.columns.start for cell in cells
    } != set(range(forming.width))
    holes = len(forming.slots) < forming.width * forming.height
    return Formed(cells, forming.overlap or empty, holes)


def laid_out(table: Tag) -> list[Cell]:
    """The table's cells in reading order, each with the rows and columns it covers."""
    return formed(table).cells


def one_grid(table: Tag) -> bool:
    """Whether the table is free of the standard's model errors and each of its slots is filled."""
    found = formed(table)
    return not (found.errors or found.holes)


def scope_of(tag: Tag) -> str:
    """The cell's `scope` keyword, matched as HTML matches an enumerated attribute, else auto."""
    stated = str(tag.get("scope", "")).translate(ASCII_LOWER)
    return stated if stated in SCOPES else "auto"


def _empty(cell: Cell) -> bool:
    return cell.tag.find(True) is None and not cell.tag.get_text().strip(" \t\n\f\r")


class _Model:
    """A laid-out table, for the HTML standard's algorithm for assigning header cells (4.9.12.2)."""

    def __init__(self, cells: list[Cell]) -> None:
        self.cells = cells
        self.slots: dict[tuple[int, int], list[Cell]] = {}
        for cell in cells:
            for row in cell.rows:
                for column in cell.columns:
                    self.slots.setdefault((column, row), []).append(cell)
        data = [cell for cell in cells if cell.tag.name == "td"]
        self.data_rows = {row for cell in data for row in cell.rows}
        self.data_columns = {column for cell in data for column in cell.columns}

    def column_header(self, cell: Cell) -> bool:
        scope = scope_of(cell.tag)
        return scope == "col" or (scope == "auto" and not self.data_rows & set(cell.rows))

    def row_header(self, cell: Cell) -> bool:
        scope = scope_of(cell.tag)
        if scope != "auto":
            return scope == "row"
        return not self.column_header(cell) and not self.data_columns & set(cell.columns)

    def _blocked(self, cell: Cell, opaque: list[Cell], upward: bool) -> bool:
        if upward:
            return any(o.columns == cell.columns for o in opaque) or not self.column_header(cell)
        return any(o.rows == cell.rows for o in opaque) or not self.row_header(cell)

    def scan(self, principal: Cell, x: int, y: int, dx: int, dy: int) -> list[Cell]:
        """The headers met going left or up from a slot, past runs of headers that hide others."""
        found: list[Cell] = []
        opaque: list[Cell] = []
        in_block = principal.tag.name == "th"
        block = [principal] if in_block else []
        while (x := x + dx) >= 0 and (y := y + dy) >= 0:
            covering = self.slots.get((x, y), [])
            if len(covering) != 1:
                continue
            current = covering[0]
            if current.tag.name == "th":
                in_block = True
                block.append(current)
                if not self._blocked(current, opaque, upward=dx == 0):
                    found.append(current)
            elif in_block:
                in_block, opaque, block = False, opaque + block, []
        return found

    def headers(self, principal: Cell) -> list[Cell]:
        found = []
        for row in principal.rows:
            found += self.scan(principal, principal.columns.start, row, -1, 0)
        for column in principal.columns:
            found += self.scan(principal, column, principal.rows.start, 0, -1)
        if (group := row_group(principal.tag)) is not None:
            found += [
                cell
                for cell in self.cells
                if cell.tag.name == "th"
                and scope_of(cell.tag) == "rowgroup"
                and row_group(cell.tag) is group
                and cell.columns.start < principal.columns.stop
                and cell.rows.start < principal.rows.stop
            ]
        kept: list[Cell] = []
        for cell in found:
            if cell is not principal and not _empty(cell) and all(k is not cell for k in kept):
                kept.append(cell)
        return kept


def headers(cells: list[Cell]) -> list[list[Cell]]:
    """Each cell's header cells, from `th` and `scope`, as the HTML standard assigns them."""
    model = _Model(cells)
    return [model.headers(cell) for cell in cells]


def titles(cells: list[Cell]) -> list[list[str]]:
    """Each cell's titles as a phrase reads them: its row group's, its row's, then its column's."""
    found = []
    for cell, heads in zip(cells, headers(cells), strict=True):

        def rank(head: Cell, cell: Cell = cell) -> tuple[int, int, int]:
            beside = 1 if set(head.rows) & set(cell.rows) else 2
            place = 0 if scope_of(head.tag) == "rowgroup" else beside
            return (place, head.rows.start, head.columns.start)

        found.append([text for head in sorted(heads, key=rank) if (text := printed(str(head.tag)))])
    return found
