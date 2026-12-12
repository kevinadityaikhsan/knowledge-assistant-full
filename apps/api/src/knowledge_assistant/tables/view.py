"""A worksheet as the model reads it: its cells by address, with runs of alike rows shown once."""

from collections import defaultdict

from openpyxl.utils.cell import get_column_letter

from knowledge_assistant.documents import notation
from knowledge_assistant.documents.spreadsheets import Cell, Sheet, is_number
from knowledge_assistant.tables.layout import position

# Rows of one pattern shown in full at the start of a run, before the run's last row.
RUN_HEAD = 3
# Distinct texts listed for each column, so every label's rows can be named however long the sheet.
LISTED_TEXTS = 300
# Characters of one cell's text.
CELL_CHARS = 200


def kind(cell: Cell) -> str:
    """Whether a cell holds a number, a mark standing in for a missing value, or words."""
    if is_number(cell):
        return "number"
    return "mark" if notation.missing(cell.text) else "text"


def _shown(cell: Cell) -> str:
    letter = cell.coordinate.rstrip("0123456789")
    text = cell.text.strip()[:CELL_CHARS]
    return f"{letter}={text}" if is_number(cell) else f"{letter}{text!r}"


def _pattern(cells: list[Cell]) -> tuple:
    """The row's columns with whether each holds words, which rows of one table share."""
    return tuple((position(cell)[1], kind(cell) == "text") for cell in cells)


def _spans(numbers: list[int]) -> str:
    """Row numbers as ranges, such as 3-7, 9."""
    found: list[list[int]] = []
    for number in sorted(numbers):
        if found and number == found[-1][-1] + 1:
            found[-1].append(number)
        else:
            found.append([number])
    return ", ".join(f"{run[0]}-{run[-1]}" if len(run) > 1 else f"{run[0]}" for run in found)


def _lines(rows: list[tuple[int, list[Cell]]]) -> list[str]:
    """The rows in full, and of each run of one pattern only its first rows and its last."""
    lines, start = [], 0
    while start < len(rows):
        end = start
        while (
            end + 1 < len(rows)
            and rows[end + 1][0] == rows[end][0] + 1
            and _pattern(rows[end + 1][1]) == _pattern(rows[start][1])
        ):
            end += 1
        run = rows[start : end + 1]
        shown = run if len(run) <= RUN_HEAD + 2 else [*run[:RUN_HEAD], run[-1]]
        for n, (number, cells) in enumerate(shown):
            if len(run) > RUN_HEAD + 2 and n == RUN_HEAD:
                lines.append(
                    f"rows {run[RUN_HEAD][0]}-{run[-2][0]}: {len(run) - RUN_HEAD - 1} more rows "
                    f"holding the same columns as row {run[0][0]}"
                )
            lines.append(f"{number}: " + " ".join(_shown(cell) for cell in cells))
        start = end + 1
    return lines


def _texts(rows: list[tuple[int, list[Cell]]]) -> list[str]:
    """Each column's distinct texts with the row each first appears in."""
    first: dict[str, dict[str, int]] = defaultdict(dict)
    for number, cells in rows:
        for cell in cells:
            if kind(cell) != "number" and (text := cell.text.strip()):
                letter = cell.coordinate.rstrip("0123456789")
                first[letter].setdefault(text[:CELL_CHARS], number)
    lines = []
    for letter in sorted(first, key=lambda found: (len(found), found)):
        listed = list(first[letter].items())
        more = f" and {len(listed) - LISTED_TEXTS} more" if len(listed) > LISTED_TEXTS else ""
        texts = ", ".join(f"{text!r}@{row}" for text, row in listed[:LISTED_TEXTS])
        lines.append(f"{letter}: {texts}{more}")
    return lines


def view(sheet: Sheet) -> str:
    """The worksheet's cells, named table ranges, merges and hidden rows, as compact text."""
    rows = sorted(
        (position(cells[0])[0], cells)
        for cells in ([c for c in row if c.text.strip()] for row in sheet.rows)
        if cells
    )
    hidden = [get_column_letter(column) for column in sorted(sheet.hidden_columns)]
    parts = [
        f"Worksheet {sheet.name!r}, cells {sheet.cell_range}.",
        "Named table ranges: "
        + (", ".join(f"{t['name']} {t['cell_range']}" for t in sheet.tables) or "none"),
        "Merged ranges: " + (", ".join(sheet.merged) or "none"),
        "Hidden rows: " + (_spans(list(sheet.hidden_rows)) or "none"),
        "Hidden columns: " + (", ".join(hidden) or "none"),
        "Cells by row, a number as =its shown text and any other text quoted:",
        *_lines(rows),
        "Each column's distinct texts, with the row each first appears in:",
        *_texts(rows),
    ]
    return "\n".join(parts)
