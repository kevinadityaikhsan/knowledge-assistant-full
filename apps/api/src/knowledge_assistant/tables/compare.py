"""Changes between two versions of a workbook's tables, compared in code from both originals."""

import asyncio
from collections import Counter, defaultdict
from typing import NamedTuple

from knowledge_assistant.clients import storage
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.documents.spreadsheets import is_number
from knowledge_assistant.tables.layout import Layout, layout, promoted, reads_as_text
from knowledge_assistant.tables.regions import regions
from knowledge_assistant.tables.structure import Table, derived, records

# Table changes listed for one version, after which one closing item counts the rest.
MAX_CHANGES = 100
# Changes listed for one worksheet, so that one busy worksheet leaves room for the others.
MAX_SHEET_CHANGES = 20
# Characters of an added or removed row's values in its change.
ROW_CHARS = 300
YEARS = range(1800, 2201)


class Row(NamedTuple):
    number: int
    key: tuple
    shown: dict[str, str]


class Found(NamedTuple):
    sheet: str
    page: int
    title: str
    rows: list[Row]


def _year_rows(laid: Layout) -> list[int]:
    """Leading data rows of years, read as headers when the header text can't tell columns apart."""
    headers = list(laid.values.values())
    if all(headers) and len(set(headers)) == len(headers):
        return []
    years = []
    for row in sorted(laid.rows)[:-1]:
        cells = [laid.rows[row].get(letter) for letter in laid.values]
        if not all(c and is_number(c) and _year(c.value) for c in cells):
            break
        years.append(row)
    return years


def _year(value: object) -> bool:
    return float(value).is_integer() and int(value) in YEARS


def _headers(laid: Layout) -> dict[str, str]:
    """Each value column's header, numbered where two columns share one."""
    named, seen = {}, defaultdict(int)
    for column in [c for c in derived(laid) if c.kind == "value"]:
        header = column.header or column.name
        seen[header] += 1
        named[column.name] = header if seen[header] == 1 else f"{header} ({seen[header]})"
    return named


def _tables(sheets: list[spreadsheets.Sheet]) -> dict[str, Found]:
    """Each queried worksheet's page, title and rows of shown values, in document order."""
    found = {}
    for part in [part for sheet in sheets for part in regions(sheet)]:
        laid = layout(part)
        if laid is None or reads_as_text(laid):
            continue
        laid = promoted(laid, _year_rows(laid))
        columns = derived(laid)
        labels = [c.name for c in columns if c.kind == "label"]
        headers = _headers(laid)
        rows = [
            Row(
                row["_row"],
                tuple(row[name] for name in labels),
                {h: shown for name, h in headers.items() if (shown := _shown(row, name))},
            )
            for row in records(Table(laid, "", "", columns, set(), set(), set()))
        ]
        # A worksheet's tables are told apart by their regions.
        key = f"{part.name} · {part.region}" if part.region else part.name
        found[key] = Found(part.name, part.page, " ".join(laid.title[:2]), rows)
    return found


def _shown(row: dict, name: str) -> str | None:
    """A cell's displayed text, or its raw value where its number format did not render."""
    shown = row[f"{name}_shown"]
    return shown if shown is not None or row[name] is None else str(row[name])


def _values(shown: dict[str, str]) -> str:
    text = "; ".join(f"{header}: {value}" for header, value in shown.items())
    return text if len(text) <= ROW_CHARS else text[:ROW_CHARS] + "…"


def _item(kind: str, summary: str, before: str | None, after: str | None, page: int) -> dict:
    return {"kind": kind, "summary": summary, "before": before, "after": after, "page": page}


def _pairs(before: list[Row], after: list[Row]) -> tuple[dict[int, Row], list[Row]]:
    """Each new row's previous row, pairing equal rows of one key first and the rest in order."""
    groups: dict[tuple, list[Row]] = defaultdict(list)
    for row in before:
        groups[row.key].append(row)
    paired: dict[int, Row] = {}
    for key in dict.fromkeys(row.key for row in after):
        olds, news = groups.pop(key, []), [row for row in after if row.key == key]
        for new in list(news):
            same = next((old for old in olds if old.shown == new.shown), None)
            if same:
                paired[new.number] = same
                olds.remove(same)
                news.remove(new)
        for old, new in zip(olds, news, strict=False):
            paired[new.number] = old
        groups[key] = olds[len(news) :]
    return paired, sorted((row for rows in groups.values() for row in rows), key=lambda r: r.number)


def _row_changes(worksheet: str, page: int, before: list[Row], after: list[Row]) -> list[dict]:
    counts = [Counter(row.key for row in rows) for rows in (before, after)]

    def name(row: Row) -> str:
        label = " · ".join(str(part) for part in row.key if part)
        # A label shared by several rows, or a row without labels, is told apart by its row.
        if not label or max(count[row.key] for count in counts) > 1:
            label = f"{label} (row {row.number})" if label else f"row {row.number}"
        return f"{worksheet} · {label}"

    paired, removed = _pairs(before, after)
    items = []
    for row in after:
        old = paired.get(row.number)
        if old is None:
            items.append(_item("added", name(row), None, _values(row.shown), page))
            continue
        for header in dict.fromkeys([*row.shown, *old.shown]):
            was, now = old.shown.get(header), row.shown.get(header)
            if was != now:
                items.append(_item("changed", f"{name(row)} · {header}", was, now, page))
    items += [_item("removed", name(row), _values(row.shown), None, page) for row in removed]
    return items


def _capped(items: list[dict], worksheet: str, limit: int, what: str) -> list[dict]:
    if len(items) <= limit:
        return items
    rest = len(items) - limit
    closing = _item("changed", f"{worksheet}{rest} more {what}", None, None, items[limit]["page"])
    return [*items[:limit], closing]


def changes(old: list[spreadsheets.Sheet], new: list[spreadsheets.Sheet]) -> list[dict]:
    """The added, removed and changed tables, rows and values from the old worksheets to the new."""
    before, after = _tables(old), _tables(new)
    old_names, new_names = {s.name for s in old}, {s.name for s in new}
    items = []
    # A table queried in only one version of a kept worksheet is compared through its passages.
    for worksheet, found in after.items():
        if found.sheet not in old_names:
            items.append(_item("added", worksheet, None, found.title or None, found.page))
        elif worksheet in before:
            listed = _row_changes(worksheet, found.page, before[worksheet].rows, found.rows)
            items += _capped(listed, f"{worksheet} · ", MAX_SHEET_CHANGES, "changes")
    for worksheet, found in before.items():
        if found.sheet not in new_names:
            items.append(_item("removed", worksheet, found.title or None, None, found.page))
    return _capped(items, "", MAX_CHANGES, "table changes")


async def table_changes(previous: dict, document: dict) -> list[dict]:
    """The table changes between two versions when both keep their original spreadsheets."""
    formats = (previous.get("source_format"), document.get("source_format"))
    kept = previous.get("original_available") and document.get("original_available")
    if not kept or not all(kind in spreadsheets.FORMATS for kind in formats):
        return []
    old = await storage.get_file(str(previous["_id"]), "source")
    new = await storage.get_file(str(document["_id"]), "source")
    return await asyncio.to_thread(
        lambda: changes(spreadsheets.read(old, formats[0]), spreadsheets.read(new, formats[1]))
    )
