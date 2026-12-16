"""What a query's conditions, labels and periods miss, pass over or carry, told beside it."""

import difflib
import re

ROW_KINDS = {"data", "subtotal", "total"}
TEXT_LITERAL = re.compile(r"'((?:[^']|'')*)'")


def _literals(sql: str) -> set[str]:
    return {text.replace("''", "'") for text in TEXT_LITERAL.findall(sql)} - ROW_KINDS


def _period_columns(card: dict) -> list[dict]:
    return [c for c in card["columns"] if c["type"] == "period" and c.get("values")]


def _ranged(sql: str, column: dict) -> bool:
    """Whether a query compares a column by order, which reads periods it does not name."""
    return bool(re.search(rf'\b{re.escape(column["name"])}"?\s*(between\b|[<>])', sql, re.I))


def unmet(blocked: list[str] | None) -> str:
    """That no row meets a query's conditions, and those that alone keep every row out."""
    if blocked is None:
        return ""
    without = ", or ".join(f"without {condition}" for condition in blocked)
    return "No row meets every condition." + (f" Rows exist {without}." if without else "")


def unmatched(sql: str, labels: list[str]) -> dict[str, list[str]]:
    """Each text a query filters on that no label matches, with the labels written most like it."""
    found = {}
    for literal in _literals(sql):
        pattern = ".*".join(map(re.escape, literal.split("%")))
        if any(re.fullmatch(pattern, label, re.I if "%" in literal else 0) for label in labels):
            continue
        plain = literal.strip("%").casefold()
        near = [label for label in labels if plain and plain in label.casefold()]
        folded = {label.casefold(): label for label in labels}
        near = near or [folded[n] for n in difflib.get_close_matches(plain, folded, n=3)]
        if near:
            found[literal] = near[:3]
    return found


def skipped(sql: str, cards: list[dict], results: dict[str, dict]) -> str:
    """The periods a query names only the two sides of, which no result of the answer holds."""
    read = {str(cell) for result in results.values() for row in result["rows"] for cell in row}
    for column in (c for card in cards for c in _period_columns(card)):
        periods = column["values"]
        named = [period in _literals(sql) for period in periods]
        if _ranged(sql, column) or sum(named) < 2:
            continue
        inside = range(named.index(True), len(named) - named[::-1].index(True))
        missing = [periods[n] for n in inside if not named[n] and periods[n] not in read]
        if missing:
            listed = " and ".join(filter(None, [", ".join(missing[:-1]), missing[-1]]))
            return f"The table also holds {listed}, which a trend over these periods shows."
    return ""


def marked(sql: str, rows: list[list], card: dict) -> list[str]:
    """What the sheet's marks say of the labels a query names or returns and its periods."""
    read = _literals(sql) | {cell for row in rows for cell in row if isinstance(cell, str)}
    for column in _period_columns(card):
        # A query that names no period of a column, or a range of them, reads them all.
        if _ranged(sql, column) or read.isdisjoint(column["values"]):
            read |= set(column["values"])
    labels: dict[str, list[str]] = {}
    for mark in card.get("marks", []):
        if mark["note"] and mark["plain"] in read:
            labels.setdefault(mark["note"], []).append(mark["plain"])
    return [f"{', '.join(dict.fromkeys(names))}: {note}" for note, names in labels.items()]
