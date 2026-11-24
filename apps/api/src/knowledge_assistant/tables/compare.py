"""What changed in a workbook's tables between two versions, compared in code value by value.

Both versions' original files are read again and laid out the same deterministic way, so the
comparison follows the source and never a model's reading of it. Tables are matched by
worksheet, rows by their labels (with the headings carried down to them), and values by column
header. Tables whose rows read as text are compared as passages instead.
"""

import asyncio
from collections import Counter

from knowledge_assistant.clients import storage
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables.layout import layout, reads_as_text
from knowledge_assistant.tables.structure import Table, derived, records

# Table changes listed for one version; one closing item counts the rest.
MAX_CHANGES = 100
# Characters of an added or removed row's values in its change.
ROW_CHARS = 300

Rows = dict[tuple, dict[str, str]]


def _tables(sheets: list[spreadsheets.Sheet]) -> dict[str, tuple[int, str, Rows]]:
    """Each queried worksheet's page, title and rows: keyed by their labels, with the shown
    values by header. Rows with the same labels are told apart by their order."""
    found = {}
    for sheet in sheets:
        laid = layout(sheet)
        if laid is None or reads_as_text(laid):
            continue
        columns = derived(laid)
        labels = [c for c in columns if c.kind == "label"]
        values = [c for c in columns if c.kind == "value"]
        seen: Counter = Counter()
        rows: Rows = {}
        for row in records(Table(laid, "", "", columns, set(), set(), set())):
            key = tuple(row[c.name] for c in labels)
            seen[key] += 1
            rows[(*key, seen[key])] = {
                c.header or c.name: row[f"{c.name}_shown"] or "" for c in values
            }
        found[sheet.name] = (sheet.page, " ".join(laid.title[:2]), rows)
    return found


def _name(key: tuple) -> str:
    return " · ".join(str(part) for part in key[:-1] if part)


def _values(shown: dict[str, str]) -> str:
    text = "; ".join(f"{header}: {value}" for header, value in shown.items() if value)
    return text if len(text) <= ROW_CHARS else text[:ROW_CHARS] + "…"


def _item(kind: str, summary: str, before: str | None, after: str | None, page: int) -> dict:
    return {"kind": kind, "summary": summary, "before": before, "after": after, "page": page}


def _row_changes(worksheet: str, page: int, before: Rows, after: Rows) -> list[dict]:
    items = []
    for key, shown in after.items():
        if key not in before:
            items.append(_item("added", f"{worksheet} · {_name(key)}", None, _values(shown), page))
    for key, shown in before.items():
        if key not in after:
            items.append(
                _item("removed", f"{worksheet} · {_name(key)}", _values(shown), None, page)
            )
    for key in before.keys() & after.keys():
        for header in dict.fromkeys([*before[key], *after[key]]):
            was, now = before[key].get(header), after[key].get(header)
            if was != now:
                summary = f"{worksheet} · {_name(key)} · {header}"
                items.append(_item("changed", summary, was, now, page))
    return items


def changes(old: list[spreadsheets.Sheet], new: list[spreadsheets.Sheet]) -> list[dict]:
    """The added, removed and changed tables, rows and values from the old version's worksheets
    to the new one's, at most MAX_CHANGES and then a count of the rest."""
    before, after = _tables(old), _tables(new)
    items = []
    for worksheet, (page, title, _) in after.items():
        if worksheet not in before:
            items.append(_item("added", worksheet, None, title or None, page))
    for worksheet, (page, title, _) in before.items():
        if worksheet not in after:
            items.append(_item("removed", worksheet, title or None, None, page))
    for worksheet in after.keys() & before.keys():
        page = after[worksheet][0]
        items += _row_changes(worksheet, page, before[worksheet][2], after[worksheet][2])
    items.sort(key=lambda item: item["page"])
    if len(items) > MAX_CHANGES:
        rest = len(items) - MAX_CHANGES
        last = items[MAX_CHANGES - 1]["page"]
        closing = _item("changed", f"{rest} more table values", None, None, last)
        items = [*items[:MAX_CHANGES], closing]
    return items


async def table_changes(previous: dict, document: dict) -> list[dict]:
    """The table changes between two versions' original spreadsheets; none unless both are
    spreadsheets."""
    formats = (previous.get("source_format"), document.get("source_format"))
    if not all(kind in spreadsheets.FORMATS for kind in formats):
        return []
    old = await storage.get_file(str(previous["_id"]), "source")
    new = await storage.get_file(str(document["_id"]), "source")
    return await asyncio.to_thread(
        lambda: changes(spreadsheets.read(old, formats[0]), spreadsheets.read(new, formats[1]))
    )
