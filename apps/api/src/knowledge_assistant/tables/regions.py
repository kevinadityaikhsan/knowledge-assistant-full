"""A worksheet's table regions: its named tables, then row bands each led by its own header row."""

from collections.abc import Callable

from openpyxl.utils.cell import range_boundaries

from knowledge_assistant.documents.spreadsheets import Sheet, is_number
from knowledge_assistant.tables.layout import position


def _slice(sheet: Sheet, inside: Callable[[int, int], bool], region: str) -> Sheet:
    """The sheet's cells inside a region, with the merges that start there."""
    rows = [[cell for cell in row if inside(*position(cell))] for row in sheet.rows]
    merged = [
        span
        for span in sheet.merged
        if inside(range_boundaries(span)[1], range_boundaries(span)[0])
    ]
    return Sheet(
        sheet.name,
        sheet.page,
        [row for row in rows if row],
        merged,
        sheet.hidden,
        [],
        sheet.hidden_rows,
        sheet.hidden_columns,
        region,
    )


def _blocks(sheet: Sheet) -> list[list[list]]:
    """The sheet's rows of cells, grouped into blocks that blank rows separate."""
    by_row: dict[int, list] = {}
    for row in sheet.rows:
        for cell in row:
            by_row.setdefault(position(cell)[0], []).append(cell)
    blocks: list[list[list]] = []
    previous = None
    for number in sorted(by_row):
        if previous is None or number != previous + 1:
            blocks.append([])
        blocks[-1].append(by_row[number])
        previous = number
    return blocks


def _headed(block: list[list]) -> bool:
    """Whether a row above the block's first number, such as a header under a title, words them."""
    lead = next((n for n, row in enumerate(block) if any(map(is_number, row))), len(block))
    below = {position(cell)[1] for row in block[lead:] for cell in row if is_number(cell)}
    return bool(below) and any(
        len(below & {position(c)[1] for c in row if c.text.strip()}) * 2 >= len(below)
        for row in block[:lead]
    )


def _starts(sheet: Sheet) -> list[int]:
    """The rows where a new table starts: after a blank row, with a header row over its numbers."""
    starts, table_above = [], False
    for block in _blocks(sheet):
        if table_above and _headed(block):
            starts.append(position(block[0][0])[0])
            table_above = False
        table_above = table_above or any(is_number(cell) for row in block for cell in row)
    return starts


def _bands(sheet: Sheet, label: str) -> list[Sheet]:
    starts = _starts(sheet)
    if not starts:
        return [sheet]
    edges = [0, *starts, 10**9]
    return [
        _slice(
            sheet,
            lambda row, _, low=low, high=high: low <= row < high,
            f"{label}table {n}".strip(),
        )
        for n, (low, high) in enumerate(zip(edges, edges[1:], strict=False), 1)
    ]


def regions(sheet: Sheet) -> list[Sheet]:
    """The sheet's tables as slices covering every cell, or the sheet itself when it holds one."""
    boxes = [(table["name"], range_boundaries(table["cell_range"])) for table in sheet.tables]
    if not boxes:
        return _bands(sheet, "")

    def named(row: int, column: int) -> bool:
        return any(
            left <= column <= right and top <= row <= bottom
            for _, (left, top, right, bottom) in boxes
        )

    found = [
        _slice(
            sheet,
            lambda row, column, box=box: box[0] <= column <= box[2] and box[1] <= row <= box[3],
            name,
        )
        for name, box in boxes
    ]
    rest = _slice(sheet, lambda row, column: not named(row, column), "")
    if rest.rows:
        found += _bands(rest, "other ")
    return found
