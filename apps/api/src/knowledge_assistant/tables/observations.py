"""A worksheet table as observations: plain labels, and a row per period its columns span."""

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from knowledge_assistant.tables.structure import (
    GROUPED,
    RESERVED,
    Column,
    Table,
    records,
    slug,
    without_marks,
)

# The column naming each row's period in a table whose value columns span periods.
PERIOD = "period"
# The types whose values add up across rows.
ADDED = ("count", "amount")


@dataclass
class Observed:
    columns: list[Column]
    rows: list[dict]
    # Each measure's worksheet column by period, in a table with a row per period.
    letters: dict[str, dict[str, str]] = field(default_factory=dict)


def measures(table: Table) -> dict[str, dict[str, Column]]:
    """Each measure's value column by period, none unless some measure spans several."""
    values = [column for column in table.columns if column.kind == "value"]
    taken = RESERVED | {column.name for column in table.columns if column.kind == "label"}
    if not all(c.period for c in values) or PERIOD in taken:
        return {}
    names: dict[tuple[str, str, str], str] = {}
    found: dict[str, dict[str, Column]] = {}
    for column in values:
        key = (column.label, column.type, column.unit)
        if key not in names:
            # A mixed column holds the value of the measure its row names, as row_unit types it.
            name = "value" if column.type == "mixed" else slug(column.label) or "measure"
            while name in taken | {PERIOD}:
                name = f"{name}_{column.letter.lower()}"
            taken |= {name}
            names[key], found[name] = name, {}
        # A measure stated twice for a period, or named after it, leaves the columns as they are.
        if column.period in found[names[key]] or column.period in column.label:
            return {}
        found[names[key]][column.period] = column
    return found if any(len(by_period) > 1 for by_period in found.values()) else {}


def _labelled(table: Table) -> list[dict]:
    """The table's rows with marks cut from labels and a parent label carried to its parts."""
    labels = [column for column in table.columns if column.kind == "label"]
    parents = [c for c in labels if c.letter in {child.parent for child in labels}]
    carried: dict[str, str] = {}
    found = []
    for record in records(table):
        row = dict(record)
        for column in labels:
            row[column.name] = without_marks(table, row[column.name])
        if row["row_kind"] == "total":
            carried = {}
        else:
            for column in parents:
                if row[column.name]:
                    carried[column.name] = row[column.name]
                    for inner in labels:
                        if inner.parent == column.letter:
                            carried.pop(inner.name, None)
                else:
                    row[column.name] = carried.get(column.name)
        found.append(row)
    return found


def _adds_up(row: dict, parts: list[dict], names: list[str]) -> bool:
    """Whether each figure the row gives is the exact sum of its parts' figures."""
    given = [name for name in names if row[name] is not None]
    return any(row[name] for name in given) and all(
        all(part[name] is not None for part in parts)
        and math.isclose(row[name], sum(part[name] for part in parts))
        for name in given
    )


def _mark_subtotals(table: Table, rows: list[dict]) -> None:
    """Marks each group's own row that adds up its parts, which a sum would count twice."""
    labels = [column for column in table.columns if column.kind == "label"]
    added = [column.name for column in table.columns if column.type in ADDED]
    for child in (column for column in labels if column.parent):
        groups = defaultdict(list)
        for row in rows:
            if row["row_kind"] == "data":
                named = (row[column.name] for column in labels if column is not child)
                groups[(row["row_group"], *named)].append(row)
        for group in groups.values():
            parts = [row for row in group if row[child.name]]
            for row in group:
                if not row[child.name] and len(parts) > 1 and _adds_up(row, parts, added):
                    row["row_kind"] = "subtotal"


def _compared(
    rows: list[dict], label: str, others: list[str], name: str, mixed: bool
) -> dict[str, list[tuple[float, float]]]:
    """Each label's figures beside the sum of the other labels', in each group naming it once."""
    groups = defaultdict(list)
    for row in rows:
        # A mixed column adds up only in the rows whose measure is a count or an amount.
        added = not mixed or row["row_unit"] in ADDED
        if row["row_kind"] == "data" and row[label] and row[name] is not None and added:
            named = (row[other] for other in others)
            # A group named by the label itself, as a heading over its rows, sets no rows apart.
            group = None if row["row_group"] == row[label] else row["row_group"]
            groups[(group, *named)].append((row[label], row[name]))
    found = defaultdict(list)
    for group in groups.values():
        if len(group) > 2 and len(dict(group)) == len(group):
            whole = sum(value for _, value in group)
            for text, value in group:
                found[text].append((value, whole - value))
    return found


def _nests(rows: list[dict], part: str, whole: str) -> bool:
    """Whether each label of one column stands under a single label of another in the data rows."""
    under: dict[str, set] = defaultdict(set)
    for row in rows:
        if row["row_kind"] == "data" and row[part]:
            under[row[part]].add(row[whole])
    return all(len(wholes) == 1 for wholes in under.values())


def totals(found: Observed) -> dict[str, str]:
    """The one label of a column, if any, that adds up its others wherever a measure compares."""
    labels = [column for column in found.columns if column.kind == "label"]
    added = [c for c in found.columns if c.type in ADDED or c.type == "mixed"]
    result = {}
    for column in (column for column in labels if column.type != "period"):
        # A part and the label it nests in name one thing twice, so neither sets the other apart.
        others = [
            c.name
            for c in labels
            if c is not column
            and not _nests(found.rows, c.name, column.name)
            and not _nests(found.rows, column.name, c.name)
        ]
        matches: Counter[str] = Counter()
        for value in added:
            compared = _compared(found.rows, column.name, others, value.name, value.type == "mixed")
            for text, pairs in compared.items():
                if all(math.isclose(own, rest) for own, rest in pairs):
                    matches[text] += sum(own != 0 for own, _ in pairs)
        # One sum can be a coincidence, and two labels that both fit leave the total unknown.
        sums = [text for text, count in matches.items() if count > 1]
        if len(sums) == 1:
            result[column.name] = sums[0]
    return result


def wholes(rows: list[tuple[str, str | None]]) -> list[str]:
    """The groups, and the total rows, among stored rows that hold others of them."""
    kinds = {kind for kind, _ in rows}
    groups = {group for kind, group in rows if kind == "subtotal" and group}
    held: dict[str, None] = {}
    for kind, group in dict.fromkeys(rows):
        names = (group or "").split(GROUPED)
        # A group's own row holds its data rows and the groups inside it.
        paths = [GROUPED.join(names[:n]) for n in range(1, len(names) + (kind == "data"))]
        held |= dict.fromkeys(path for path in paths if path in groups)
    total = ["the total"] if "total" in kinds and len(kinds) > 1 else []
    return [*total, *(path.split(GROUPED)[-1] for path in held)]


def observed(table: Table) -> Observed:
    """The table's columns and rows as they are stored and queried."""
    rows, found = _labelled(table), measures(table)
    _mark_subtotals(table, rows)
    if not found:
        return Observed(table.columns, rows)
    labels = [column for column in table.columns if column.kind == "label"]
    kept = [*(key for key in rows[0] if key in RESERVED), *(c.name for c in labels)] if rows else []
    columns = [*labels, Column("", PERIOD, "", "period", "Period")]
    for name, by_period in found.items():
        first = next(iter(by_period.values()))
        columns.append(Column("", name, first.label, first.type, first.label, first.unit))
    turned = []
    for row in rows:
        for period in dict.fromkeys(c.period for c in table.columns if c.kind == "value"):
            cells: dict = {}
            for name, by_period in found.items():
                source = by_period[period].name if period in by_period else ""
                cells |= {name: row.get(source), f"{name}_shown": row.get(f"{source}_shown")}
            if any(value is not None for value in cells.values()):
                turned.append({**{key: row[key] for key in kept}, PERIOD: period, **cells})
    letters = {name: {p: c.letter for p, c in found[name].items()} for name in found}
    return Observed(columns, turned, letters)
