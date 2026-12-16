"""A specification's blocks joined into whole tables, each started at the headings over its rows."""

from typing import NamedTuple

from openpyxl.utils.cell import column_index_from_string, get_column_letter

from knowledge_assistant.documents.spreadsheets import Sheet, is_number
from knowledge_assistant.tables.layout import box, inside
from knowledge_assistant.tables.structure import VALUE_TYPES, LeftOut, SheetSpec, TableSpec


def _join(upper: TableSpec, lower: TableSpec) -> TableSpec:
    """One table of a table and the block under it, read under the table's header rows."""
    a, b = box(upper.cell_range), box(lower.cell_range)
    left, right, top, bottom = min(a[0], b[0]), max(a[1], b[1]), a[2], max(a[3], b[3])
    letters = {role.letter for role in upper.columns}
    return upper.model_copy(
        update={
            "cell_range": f"{get_column_letter(left)}{top}:{get_column_letter(right)}{bottom}",
            "description": upper.description or lower.description,
            "columns": [*upper.columns, *(r for r in lower.columns if r.letter not in letters)],
            "rows": [*upper.rows, *lower.rows],
            "measures": [*upper.measures, *(m for m in lower.measures if m not in upper.measures)],
            "marks": [*upper.marks, *(m for m in lower.marks if m not in upper.marks)],
        }
    )


class Joined(NamedTuple):
    spec: SheetSpec
    # A sentence for each join, which the faults of the joined tables are read with.
    joins: list[str]
    # Each joined table's row spans with the kind of quantity their block states.
    kinds: dict[str, list[tuple[int, int, str]]]
    faults: list[str]


def _kinds(
    blocks: list[tuple[TableSpec, int, int]],
) -> tuple[list[str], list[tuple[int, int, str]], list[str]]:
    """The columns blocks type apart, which turn mixed, each block's rows' kind and the misses."""
    types: dict[str, set[str]] = {}
    for block, _, _ in blocks:
        for role in (r for r in block.columns if r.type in VALUE_TYPES):
            types.setdefault(role.letter, set()).add(role.type)
    mixed = sorted(
        (k for k, found in types.items() if len(found) > 1), key=column_index_from_string
    )
    spans, faults = [], []
    for block, top, bottom in blocks:
        own = {role.type for role in block.columns if role.letter in mixed}
        # A mixed block's rows take their kinds from its measures.
        if len(own - {"mixed"}) > 1 or ("mixed" in own and len(own) > 1):
            faults.append(
                f"{block.cell_range} types the columns {', '.join(mixed)} as several kinds, "
                "so its rows hold no one kind."
            )
        elif own and own != {"mixed"}:
            spans.append((top, bottom, own.pop()))
    return mixed, spans, faults


def _widened(found: list[TableSpec], grid: dict, named: set[str]) -> list[str]:
    """Each table started at the leftmost heading over its rows, with a sentence for each."""
    widened = []
    for n, table in enumerate(found):
        left, right, top, bottom = box(table.cell_range)
        first = max(table.header_rows, default=top - 1) + 1
        values = {
            column_index_from_string(r.letter) for r in table.columns if r.type in VALUE_TYPES
        }
        filled = {
            row for (row, column), cell in grid.items() if column in values and cell.text.strip()
        }
        others = [t.cell_range for t in found if t is not table]
        # A text left of a table in a row of it without values heads the rows below it.
        columns = [
            column
            for (row, column), cell in grid.items()
            if first <= row <= bottom
            and column < left
            and row not in filled
            and cell.text.strip()
            and not is_number(cell)
            and not any(inside((row, column), other) for other in others)
        ]
        if columns and table.cell_range not in named:
            cell_range = (
                f"{get_column_letter(min(columns))}{top}:{get_column_letter(right)}{bottom}"
            )
            found[n] = table.model_copy(update={"cell_range": cell_range})
            widened.append(
                f"{table.cell_range} starts at column {get_column_letter(min(columns))}, where "
                f"headings over its rows stand, so it is {cell_range}."
            )
    return widened


def joined_tables(spec: SheetSpec, sheet: Sheet, grid: dict) -> Joined:
    """The specification with each block under the header of the table above it joined to it."""
    named = {table["cell_range"] for table in sheet.tables}
    found: list[TableSpec] = []
    blocks: list[list[tuple[TableSpec, int, int]]] = []
    # A table without value columns holds no quantity, so its cells stay worksheet text.
    textual = [t for t in spec.tables if not any(r.type in VALUE_TYPES for r in t.columns)]
    joins = [f"{t.cell_range} holds no value column, so its cells stay text." for t in textual]
    quantified = [t for t in spec.tables if t not in textual]
    for table in sorted(quantified, key=lambda t: box(t.cell_range)[2:]):
        upper = found[-1] if found else None
        values = {r.letter for r in table.columns if r.type in VALUE_TYPES}
        left, right, top, bottom = box(table.cell_range)
        if table.header_rows and min(table.header_rows) < top:
            # A block naming header rows above it starts at them, as a table starts at its header.
            first = min(table.header_rows)
            cell_range = f"{get_column_letter(left)}{first}:{get_column_letter(right)}{bottom}"
            table = table.model_copy(update={"cell_range": cell_range})
        # A block naming no header rows, or the table's own, reads its columns from that header.
        if (
            upper
            and sorted(table.header_rows) in ([], sorted(upper.header_rows))
            and table.cell_range not in named
            and values <= {r.letter for r in upper.columns if r.type in VALUE_TYPES}
        ):
            found[-1] = _join(upper, table)
            blocks[-1].append((table, top, bottom))
            joins.append(
                f"{table.cell_range} reads its columns from the header of {upper.cell_range}, "
                f"so the two are one table, {found[-1].cell_range}."
            )
        else:
            found.append(table)
            blocks.append([(table, top, bottom)])
    joins += _widened(found, grid, named)
    kinds, faults = {}, []
    for n, parts in enumerate(blocks):
        mixed, spans, missed = _kinds(parts)
        faults += missed
        if mixed:
            # Columns the blocks type apart hold, row by row, the kind each block gives its rows.
            columns = [
                r.model_copy(update={"type": "mixed", "unit": ""}) if r.letter in mixed else r
                for r in found[n].columns
            ]
            found[n] = found[n].model_copy(update={"columns": columns})
            kinds[found[n].cell_range] = spans
            joins.append(
                f"In {found[n].cell_range}, columns {', '.join(mixed)} hold the kind of quantity "
                "each block gives its rows."
            )
    # A number in a label column of a table kept as text, such as a list's, is text with it.
    labels = [
        LeftOut(cell_range=f"{r.letter}{top}:{r.letter}{bottom}", reason="")
        for t in textual
        for _, _, top, bottom in [box(t.cell_range)]
        for r in t.columns
    ]
    update = {"tables": found, "left_out": [*spec.left_out, *labels]}
    return Joined(spec.model_copy(update=update), joins, kinds, faults)
