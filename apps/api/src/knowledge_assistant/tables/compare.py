"""Changes between two versions of a workbook's tables, compared in code from their stored rows."""

import asyncio
from collections import Counter, defaultdict
from typing import NamedTuple

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables.store import stored
from knowledge_assistant.tables.structure import VALUE_TYPES

# Table changes listed for one version, after which one closing item counts the rest.
MAX_CHANGES = 100
# Changes listed for one worksheet, so that one busy worksheet leaves room for the others.
MAX_SHEET_CHANGES = 20
# Characters of an added or removed row's values in its change.
ROW_CHARS = 300


class Row(NamedTuple):
    number: int
    key: tuple
    shown: dict[str, str]


class Worksheet(NamedTuple):
    name: str
    page: int
    title: str
    rows: list[Row]


def _headers(columns: list[dict]) -> dict[str, str]:
    """Each value column's header as the sheet writes it, numbered where two columns share one."""
    named, seen = {}, defaultdict(int)
    for column in (c for c in columns if c["type"] in VALUE_TYPES):
        header = column["header"] or column["label"] or column["name"]
        seen[header] += 1
        named[column["name"]] = header if seen[header] == 1 else f"{header} ({seen[header]})"
    return named


def _rows(card: dict, rows: list[dict]) -> list[Row]:
    """A stored table's rows, each with its label values and its values as the sheet shows them."""
    labels = [c["name"] for c in card["columns"] if c["type"] not in VALUE_TYPES]
    headers = _headers(card["columns"])
    return [
        Row(
            row["_row"],
            tuple(row[name] for name in labels),
            {h: shown for name, h in headers.items() if (shown := _shown(row, name))},
        )
        for row in rows
    ]


def worksheets(cards: list[dict], rows: dict[str, list[dict]]) -> dict[str, Worksheet]:
    """Each worksheet in workbook order, with its page, first table title and its tables' rows."""
    # A worksheet's rows are compared together, however each version divides it into tables.
    by_sheet: dict[str, list[dict]] = defaultdict(list)
    for card in cards:
        by_sheet[card["worksheet"]].append(card)
    return {
        name: Worksheet(
            name,
            own[0]["page"],
            own[0]["title"],
            [row for card in own for row in _rows(card, rows[card["table"]])],
        )
        for name, own in by_sheet.items()
    }


def _shown(row: dict, name: str) -> str | None:
    """A cell's displayed text, or its raw value where its number format did not render."""
    shown = row[f"{name}_shown"]
    return shown if shown is not None or row[name] is None else str(row[name])


def _values(shown: dict[str, str]) -> str:
    text = "; ".join(f"{header}: {value}" for header, value in shown.items())
    return text if len(text) <= ROW_CHARS else text[:ROW_CHARS] + "…"


def _item(kind: str, summary: str, before: str | None, after: str | None, sheet: Worksheet) -> dict:
    place = {"page": sheet.page, "worksheet": sheet.name}
    return {"kind": kind, "summary": summary, "before": before, "after": after, **place}


def _pairs(before: list[Row], after: list[Row]) -> tuple[dict[int, Row], list[Row]]:
    """Each new row's previous row by the new row's place, equal rows of one key paired first."""
    groups: dict[tuple, list[Row]] = defaultdict(list)
    for row in before:
        groups[row.key].append(row)
    paired: dict[int, Row] = {}
    for key in dict.fromkeys(row.key for row in after):
        olds = groups.pop(key, [])
        news = [at for at, row in enumerate(after) if row.key == key]
        for at in list(news):
            same = next((old for old in olds if old.shown == after[at].shown), None)
            if same:
                paired[at] = same
                olds.remove(same)
                news.remove(at)
        for old, at in zip(olds, news, strict=False):
            paired[at] = old
        groups[key] = olds[len(news) :]
    removed = (row for rows in groups.values() for row in rows)
    return paired, sorted(removed, key=lambda row: row.number)


def _row_changes(worksheet: str, before: Worksheet, after: Worksheet) -> list[dict]:
    counts = [Counter(row.key for row in version.rows) for version in (before, after)]

    def name(row: Row) -> str:
        label = " · ".join(str(part) for part in row.key if part)
        # A label shared by several rows, or a row without labels, is told apart by its row.
        if not label or max(count[row.key] for count in counts) > 1:
            label = f"{label} (row {row.number})" if label else f"row {row.number}"
        return f"{worksheet} · {label}"

    paired, removed = _pairs(before.rows, after.rows)
    items = []
    for at, row in enumerate(after.rows):
        old = paired.get(at)
        if old is None:
            items.append(_item("added", name(row), None, _values(row.shown), after))
            continue
        for header in dict.fromkeys([*row.shown, *old.shown]):
            was, now = old.shown.get(header), row.shown.get(header)
            if was != now:
                items.append(_item("changed", f"{name(row)} · {header}", was, now, after))
    items += [_item("removed", name(row), _values(row.shown), None, before) for row in removed]
    return items


def _capped(items: list[dict], worksheet: str, limit: int, what: str) -> list[dict]:
    if len(items) <= limit:
        return items
    rest = len(items) - limit
    told = {"kind": "changed", "summary": f"{worksheet}{rest} more {what}"}
    return [*items[:limit], {**items[limit], **told, "before": None, "after": None}]


def changes(
    before: dict[str, Worksheet],
    after: dict[str, Worksheet],
    old_sheets: set[str],
    new_sheets: set[str],
) -> list[dict]:
    """The worksheets added and removed and the rows and values changed between two versions."""
    items = []
    # A kept worksheet holding tables in only one version is compared through its passages.
    for worksheet, found in after.items():
        if worksheet not in old_sheets:
            items.append(_item("added", worksheet, None, found.title or None, found))
        elif worksheet in before:
            listed = _row_changes(worksheet, before[worksheet], found)
            items += _capped(listed, f"{worksheet} · ", MAX_SHEET_CHANGES, "changes")
    for worksheet, found in before.items():
        if worksheet not in new_sheets:
            items.append(_item("removed", worksheet, found.title or None, None, found))
    return _capped(items, "", MAX_CHANGES, "table changes")


async def _stored(document: dict) -> dict[str, Worksheet]:
    record = await documents.find_one({"_id": document["_id"]}, {"tables": 1})
    cards = (record or {}).get("tables") or []
    if not cards:
        return {}
    data = await storage.get_file(str(document["_id"]), "tables")
    rows = await asyncio.to_thread(stored, data, [card["table"] for card in cards])
    return worksheets(cards, rows)


async def table_changes(
    previous: dict, document: dict, old_sheets: set[str], new_sheets: set[str]
) -> list[dict]:
    """The table changes between two spreadsheet versions, given each version's worksheets."""
    formats = (previous.get("source_format"), document.get("source_format"))
    if not all(kind in spreadsheets.FORMATS for kind in formats):
        return []
    return changes(await _stored(previous), await _stored(document), old_sheets, new_sheets)
