"""The row roles and divisions that a table's exact sums prove, given to it in code."""

import math

from knowledge_assistant.tables.observations import ADDED, observed, totals
from knowledge_assistant.tables.structure import Column, Table, records


def _levels(table: Table) -> tuple[set[int], set[str]]:
    """The rows reading a label whose rows all add up the rows below them, and those columns."""
    rows = records(table)
    added = [c.name for c in table.columns if c.type in ADDED]
    found: set[int] = set()
    letters: set[str] = set()
    for column in (c for c in table.columns if c.kind == "label" and c.type != "period"):
        texts = [row[column.name] for row in rows]
        first = {text: n for n, text in reversed(list(enumerate(texts)))}
        for text, at in first.items():
            reading = [n for n, found_text in enumerate(texts) if found_text == text]
            proven, disproven = 0, False
            for n in reading:
                if rows[n]["row_kind"] == "total":
                    disproven = True
                    break
                # Its parts run to the next row of its level or of a level above it.
                end = next(
                    (m for m in range(n + 1, len(rows)) if first.get(texts[m], at) <= at),
                    len(rows),
                )
                parts = rows[n + 1 : end]
                for name in (name for name in added if rows[n][name] is not None and parts):
                    values = [part[name] for part in parts]
                    if None in values or not math.isclose(rows[n][name], sum(values)):
                        disproven = True
                    else:
                        proven += 1
            if text and proven > 1 and not disproven:
                found |= {rows[n]["_row"] for n in reading}
                letters.add(column.letter)
    return found, letters


def _divides(rows: list[dict], part: Column, whole: Column) -> bool:
    """Whether some label of one column stands beside several labels of another."""
    parts: dict[str, set[str]] = {}
    for row in rows:
        if row[whole.name] and row[part.name]:
            parts.setdefault(row[whole.name], set()).add(row[part.name])
    return any(len(found) > 1 for found in parts.values())


def proven(table: Table) -> None:
    """Gives the roles exact sums prove and drops the divisions the rows contradict."""
    found = observed(table)
    for name, label in totals(found).items():
        table.total_rows |= {row["_row"] for row in found.rows if row[name] == label}
    levels, level_columns = _levels(table)
    letters = {column.letter: column for column in table.columns}
    for column in table.columns:
        whole = letters.get(column.parent)
        # A column naming levels names no groups, and one part per group divides none of them.
        if whole and (whole.letter in level_columns or not _divides(found.rows, column, whole)):
            column.parent = ""
    order = sorted([*table.layout.rows, *table.layout.headings])
    table.subtotal_rows |= levels
    # A level row heads a group only where rows of a lower level follow it.
    above = levels | table.total_rows
    for row in levels:
        if order.index(row) + 1 < len(order) and order[order.index(row) + 1] not in above:
            table.group_rows.setdefault(row, 1)
