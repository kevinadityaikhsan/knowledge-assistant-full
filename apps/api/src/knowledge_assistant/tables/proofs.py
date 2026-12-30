"""The row roles, groups and divisions that a table's exact sums prove, given to it in code."""

import math
from bisect import bisect
from collections import defaultdict

from knowledge_assistant.tables.observations import ADDED, Observed, observed, totals
from knowledge_assistant.tables.structure import Column, Table, records


def _levels(table: Table) -> tuple[dict[int, int], set[str]]:
    """Each row's level where the rows reading its label add up those below, and those columns."""
    rows = records(table)
    added = [c.name for c in table.columns if c.type in ADDED]
    over = [bisect(sorted(table.layout.headings), row["_row"]) for row in rows]
    found: dict[int, int] = {}
    letters: set[str] = set()
    for column in (c for c in table.columns if c.kind == "label" and c.type != "period"):
        texts = [row[column.name] for row in rows]
        first = {text: n for n, text in reversed(list(enumerate(texts)))}
        level = 0
        for text, at in sorted(first.items(), key=lambda item: item[1]):
            reading = [n for n, found_text in enumerate(texts) if found_text == text]
            proven, disproven = 0, False
            for n in reading:
                if rows[n]["row_kind"] == "total":
                    disproven = True
                    break
                # Its parts run to the next heading or row of its level or of a level above it.
                below = range(n + 1, len(rows))
                end = next(
                    (m for m in below if first.get(texts[m], at) <= at or over[m] != over[n]),
                    len(rows),
                )
                parts = rows[n + 1 : end]
                for name in (name for name in added if rows[n][name] is not None and parts):
                    values = [part[name] for part in parts]
                    if None in values or not math.isclose(rows[n][name], sum(values)):
                        disproven = True
                    else:
                        # Zeros add up to zero whatever the rows below hold.
                        proven += rows[n][name] != 0
            if text and proven > 1 and not disproven:
                level += 1
                found |= dict.fromkeys((rows[n]["_row"] for n in reading), level)
                letters.add(column.letter)
    return found, letters


def _divides(rows: list[dict], part: Column, whole: Column) -> bool:
    """Whether some label of one column stands beside several labels of another."""
    parts: dict[str, set[str]] = {}
    for row in rows:
        if row[whole.name] and row[part.name]:
            parts.setdefault(row[whole.name], set()).add(row[part.name])
    return any(len(found) > 1 for found in parts.values())


def _joined(table: Table) -> tuple[list[tuple[int, int]], set[int]]:
    """The first and last row of the groups a group row adds up after its own, and all such rows."""
    rows = records(table)
    added = [c.name for c in table.columns if c.type in ADDED]
    labels = [c.name for c in table.columns if c.kind == "label" and c.type != "period"]
    # A total row stands outside every group.
    level = {
        n: 0 if row["row_kind"] == "total" else table.group_rows[row["_row"]]
        for n, row in enumerate(rows)
        if row["_row"] in table.group_rows or row["row_kind"] == "total"
    }

    def adds_up(n: int, after: list[int], size: int) -> bool:
        own = [row for row in rows[n + 1 : after[0]] if row["row_kind"] == "data"]
        parts = own + [rows[m] for m in after[:size]]
        return all(
            math.isclose(rows[n][name] or 0, sum(part[name] or 0 for part in parts))
            for name in added
        )

    # Each place of one group, as in every period's rows, with where the groups after it start.
    places: dict[tuple, list[tuple[int, list[int]]]] = defaultdict(list)
    for n in (n for n in level if level[n]):
        outer = (m for m in range(n + 1, len(rows)) if level.get(m, level[n]) < level[n])
        end = next(outer, len(rows))
        after = [m for m in range(n + 1, end) if level.get(m) == level[n]] + [end]
        places[tuple(rows[n][name] for name in labels)].append((n, after))
    found, wholes = [], set()
    # An inner group's row is told from its parts before the group around it is added up.
    for place in sorted(places.values(), key=lambda place: -level[place[0][0]]):
        # One sum can be a coincidence, so the group's figures other than zero are several.
        if sum(bool(rows[n][name]) for n, _ in place for name in added) < 2:
            continue
        # A group alone after a row with none of its own can be the same group, named twice.
        least = 0 if all(after[0] > n + 1 for n, after in place) else 2
        most = min(len(after) for _, after in place)
        fits = (s for s in range(least, most) if all(adds_up(*at, s) for at in place))
        if (size := next(fits, None)) is None:
            continue
        for n, after in place:
            rows[n]["row_kind"] = "subtotal"
            wholes.add(rows[n]["_row"])
            if size:
                found.append((rows[after[0]]["_row"], rows[after[size] - 1]["_row"]))
    return found, wholes


def _apart(rows: list[dict], names: list[str], added: list[str]) -> dict[tuple, list[float]]:
    """The figures of the marked rows that share no label and no group with a data row."""
    places = [*names, "row_group"]
    data = [row for row in rows if row["row_kind"] == "data"]
    shared = {(name, row[name]) for row in data for name in places if row[name]}
    return {
        tuple(row[name] for name in names): [row[name] or 0 for name in added]
        for row in rows
        if row["row_kind"] != "data" and not shared & {(name, row[name]) for name in places}
    }


def _periods(found: Observed) -> list[tuple[list[dict], list[float]]]:
    """Each period's rows with what its data rows lack of its total, or nothing without totals."""
    added = [column.name for column in found.columns if column.type in ADDED]
    dated = [column.name for column in found.columns if column.type == "period"]
    periods: dict[tuple, list[dict]] = defaultdict(list)
    for row in found.rows:
        periods[tuple(row[name] for name in dated)].append(row)
    compared = []
    for rows in periods.values():
        wholes = [[row[name] or 0 for name in added] for row in rows if row["row_kind"] == "total"]
        if not wholes:
            return []
        data = [sum(row[n] or 0 for row in rows if row["row_kind"] == "data") for n in added]
        lack = [whole - part for whole, part in zip(max(wholes, key=sum), data, strict=True)]
        compared.append((rows, lack))
    return compared


def _lacked(found: Observed) -> set[int]:
    """The marked rows of the one thing holding what the data rows lack of each period's total."""
    added = [column.name for column in found.columns if column.type in ADDED]
    names = [c.name for c in found.columns if c.kind == "label" and c.type != "period"]
    periods = _periods(found)
    lacks = [lack for _, lack in periods]
    apart = [_apart(rows, names, added) for rows, _ in periods]
    none = [0] * len(added)
    fits = [
        thing
        for thing in {thing for held in apart for thing in held}
        if all(
            all(map(math.isclose, held.get(thing, none), lack))
            for held, lack in zip(apart, lacks, strict=True)
        )
    ]
    if len(fits) != 1 or not any(map(any, lacks)):
        return set()
    return {row["_row"] for row in found.rows if tuple(row[name] for name in names) == fits[0]}


def _adds_up_above(figures: list[float], above: list[list[float]]) -> bool:
    """Whether some run of the rows right above a row adds up to each of its figures."""
    runs = [0.0] * len(figures)
    for row in reversed(above):
        if all(map(math.isclose, runs, figures)):
            return True
        runs = [run + value for run, value in zip(runs, row, strict=True)]
    return all(map(math.isclose, runs, figures))


def _repeated(found: Observed) -> set[int]:
    """The data rows of the one thing that repeats rows above it, past each period's total."""
    added = [column.name for column in found.columns if column.type in ADDED]
    names = [c.name for c in found.columns if c.kind == "label" and c.type != "period"]
    fits: list[dict[tuple, int]] = []
    for rows, lack in _periods(found):
        data = [row for row in rows if row["row_kind"] == "data"]
        figures = [[row[name] or 0 for name in added] for row in data]
        # A total can also leave a row out, so the excess alone does not prove a repetition.
        fits.append(
            {
                tuple(row[name] for name in names): sum(map(bool, own))
                for n, (row, own) in enumerate(zip(data, figures, strict=True))
                if all(math.isclose(value, -short) for value, short in zip(own, lack, strict=True))
                and _adds_up_above(own, figures[:n])
            }
        )
    things = set.intersection(*map(set, fits)) if fits else set()
    # One sum can be a coincidence, so the thing's figures other than zero are several.
    things = {thing for thing in things if sum(fit[thing] for fit in fits) > 1}
    if len(things) != 1:
        return set()
    return {row["_row"] for row in found.rows if tuple(row[name] for name in names) in things}


def proven(table: Table) -> None:
    """Gives the roles and groups exact sums prove and drops the divisions the rows contradict."""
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
    table.subtotal_rows |= levels.keys()
    # The levels stand inside the headings' groups, and where the model places the first of them.
    headed = [level for row, level in table.group_rows.items() if row in table.layout.headings]
    given = [table.group_rows[row] - levels[row] for row in levels if row in table.group_rows]
    for row, level in levels.items():
        table.group_rows.setdefault(row, level + min(given, default=max(headed, default=0)))
    joined, wholes = _joined(table)
    table.subtotal_rows |= wholes
    for start, end in joined:
        for row in (row for row in table.group_rows if start <= row <= end):
            table.group_rows[row] += 1
    lacked = _lacked(observed(table))
    table.total_rows -= lacked
    table.subtotal_rows -= lacked
    table.subtotal_rows |= _repeated(observed(table))
