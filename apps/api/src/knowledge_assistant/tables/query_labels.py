"""What a query's conditions, labels and periods miss, pass over or carry, told beside it."""

import re

from knowledge_assistant.tables.store import CARD_CHARS

# Labels a refusal lists for the model, which beyond them lists the labels by a query.
LISTED_LABELS = 40

ROW_KINDS = {"data", "subtotal", "total"}
TEXT_LITERAL = re.compile(r"'((?:[^']|'')*)'")
# Groups one note names.
NAMED_WHOLES = 3
TWICE = (
    "The rows this query reads include {wholes} beside rows already held there, so a sum, average "
    "or count over them all takes those rows twice. Add up only rows whose row_kind is 'data'."
)
MISSED = (
    "The condition on row_kind or row_group leaves out {rows}, and no row the query reads inside "
    "them holds those figures, so a ranking, sum or comparison lacks them: read those rows too."
)
OVER = (
    "The sum of {columns} is more than the sheet's own total, so the rows added up count the same "
    "things in several ways, as breakdowns by different groups do, or hold figures that do not "
    "add up. Add up the rows of one breakdown alone, or read the total's row."
)
# Code cannot tell a count a rate is measured over from one it measures, so the model does.
ZEROS = (
    "Rows with a rate of 0 also hold a count of 0: {counts}. Where that count is the group the "
    "rate is measured over, the row has no rate. Where it is what the rate measures, the rate is "
    "truly 0."
)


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


def _listed(names: list[str]) -> str:
    """The first of some names, and that there are others."""
    more = ["others"] if len(names) > NAMED_WHOLES else []
    return ", ".join([*(name[:CARD_CHARS] for name in names[:NAMED_WHOLES]), *more])


def apart(found: dict) -> list[str]:
    """Notes on rows a query adds up beside their parts, leaves out whole or counts past a total."""
    # A query that no row meets is told its conditions, which says what it leaves out.
    missed = found["missed"] if found["blocked"] is None else []
    return [
        TWICE.format(wholes=_listed(found["wholes"])) if found["wholes"] else "",
        MISSED.format(rows=_listed(missed)) if missed else "",
        OVER.format(columns=_listed(found["over"])) if found["over"] else "",
    ]


def empty(zeros: dict[tuple[str, ...], list[str]]) -> str:
    """The counts at 0 that a result shows a rate of 0 without, by the rows holding them."""
    counts = [f"{_listed(rows)} in {', '.join(names)}" for names, rows in zeros.items()]
    return ZEROS.format(counts="; ".join(counts)) if counts else ""


def _unmatched(sql: str, labels: list[str]) -> list[str]:
    """Each text a query filters on that no label matches."""
    found = []
    for literal in sorted(_literals(sql)):
        pattern = ".*".join(map(re.escape, literal.split("%")))
        if not any(re.fullmatch(pattern, label, re.I if "%" in literal else 0) for label in labels):
            found.append(literal)
    return found


def unlabelled(sql: str, labels: list[str]) -> str:
    """The texts a query filters on that name no row, with the labels the model chooses among."""
    missed = _unmatched(sql, labels)
    if not missed:
        return ""
    named = ", ".join(f"'{literal}'" for literal in missed)
    # Which label means a missed text is a judgement of meaning, so the model makes it.
    if len(written := sorted(set(labels))) <= LISTED_LABELS:
        return f"No row is labelled {named}. The labels are {', '.join(map(repr, written))}."
    return f"No row is labelled {named}. List the labels with SELECT DISTINCT to choose one."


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
