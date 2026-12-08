"""Read-only SQL over the offered tables, with each result typed, rounded and cited."""

import asyncio
import difflib
import json
import logging
import math
import re
from uuid import uuid4

import duckdb
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, Field, ValidationError

from knowledge_assistant.clients import storage
from knowledge_assistant.documents import notation, number_formats
from knowledge_assistant.shared.tasks import finish
from knowledge_assistant.tables import cited_cells
from knowledge_assistant.tables.sandbox import QueryError, Source, Workspace
from knowledge_assistant.tables.store import database
from knowledge_assistant.tables.structure import VALUE_TYPES, Column

logger = logging.getLogger(__name__)

UNAVAILABLE = "The spreadsheet tables could not be queried."
META = {"row_kind", "row_hidden", "row_unit"}
LABEL_TYPES = ("category", "ordinal", "period", "text")
ROW_KINDS = {"data", "subtotal", "total"}
TEXT_LITERAL = re.compile(r"'((?:[^']|'')*)'")
# A displayed number: digits, grouped by thousands or not, with any decimals.
SHOWN_NUMBER = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
LEFT_OUT = (
    "LIMIT left rows out: these are the first by this order alone. Rank by another column in a "
    "query of its own before naming its highest or lowest."
)

TABLE_GUIDANCE = """## Tables (DescribeTable, RunSql)
`available_tables` lists the tables this answer can query: workbook tables (`a1`, `a2`, ...) and
tables read from the numbered passages (`p1`, `p2`, ...). Each lists its columns with their type,
label, unit and period, and the first ones list their rows by label. Every table has:
- `_row`, the row number; `row_kind`, `'data'`, `'subtotal'` or `'total'`; `row_group`, the group
  label of sectioned rows; `row_hidden`, whether the sheet's author hid the row, which totals count
  and lists and charts leave out unless the question asks for it; `row_unit`, each row's unit
  (percent, count, amount or measure) in a table with a mixed column.
- label columns, and value columns paired with `<name>_shown`, their displayed text.
Call DescribeTable only when a brief leaves the rows or columns unclear. RunSql runs one
read-only DuckDB SELECT to look up or compute a value, and returns a numbered source to cite as
[N]:
- Select `_row`, label columns and stored value columns directly, without expressions, so each
  value keeps its cell and displayed text.
- Match labels with ILIKE '%name%', as a sheet may add footnote marks: 'ENGLAND (5)'.
- Compute aggregates, joins, ratios and every difference the answer states, as percentages or
  percentage points, in SQL, leaving out subtotal and total rows (`row_kind = 'data'`) unless the
  question asks for them.
- Never state a table number that no query or passage returned."""


class DescribeTable(BaseModel):
    """Inspect every column, group, note and listed row of one available table."""

    alias: str = Field(pattern=r"^[ap][0-9]+$")


class RunSql(BaseModel):
    """Run one read-only DuckDB SELECT over the available tables by alias."""

    sql: str = Field(max_length=4000)


def _source(document: dict, card: dict, sql: str, result: dict, cells: list[str]) -> dict:
    lines = [" | ".join(result["columns"])]
    lines += [
        " | ".join("" if value is None else str(_readable(value)) for value in row)
        for row in result["rows"]
    ]
    if result["truncated"]:
        lines.append("(more rows not shown)")
    notes = " ".join(card["notes"][:5])
    return {
        "document_id": str(document["_id"]),
        "filename": document["filename"],
        "chunk_id": None,
        "page_start": card["page"],
        "page_end": card["page"],
        "worksheet": card["worksheet"],
        "cell_range": card["source_range"],
        "section": card["worksheet"],
        "cells": cells,
        "text": f"{card['title']} ({card['worksheet']}, {card['cell_range']}). "
        f"{card['description']}\nNotes: {notes}\nVerified SQL over the native workbook:\n{sql}\n"
        "Result:\n" + "\n".join(lines),
    }


def _cite(
    document: dict, card: dict, sql: str, result: dict, cells: list[str], sources: list[dict]
) -> int:
    """The number of a worksheet's query source, which every query on it in one answer shares."""
    found = _source(document, card, sql, result, cells)
    place = (found["document_id"], found["worksheet"])
    for number, source in enumerate(sources, 1):
        if source.get("queried") and (source["document_id"], source["worksheet"]) == place:
            source["text"] += "\n\n" + found["text"]
            source["cells"] = list(dict.fromkeys([*source["cells"], *cells]))
            return number
    sources.append({**found, "queried": True})
    return len(sources)


def _cells(result: dict, card: dict) -> list[str]:
    """The cells of the stored columns a query read, aggregated or not, in the rows it read."""
    letters = {column["name"]: column["letter"] for column in card["columns"]}
    read = [o["column"] for o in result.get("origins") or [] if o and o.get("column") in letters]
    return cited_cells.query_cells(
        result.get("read_rows"), [letters[name] for name in dict.fromkeys(read) if letters[name]]
    )


def _role(stored: str | None, columns: dict[str, dict]) -> str:
    if stored == "_row":
        return "row"
    if stored == "row_group":
        return "label"
    if stored in META:
        return "meta"
    if stored and stored.endswith("_shown") and stored[:-6] in columns:
        return "shown"
    column = columns.get(stored or "")
    if column is None:
        return "other"
    return "value" if column["type"] in VALUE_TYPES else "label"


def _described(name: str, stored: str | None, role: str, column: dict) -> dict:
    return {
        "name": name,
        "stored": stored,
        "role": role,
        "type": column.get("type") or ("category" if role == "label" else ""),
        "label": "Group" if stored == "row_group" else column.get("label", ""),
        "header": column.get("header", ""),
        "unit": column.get("unit", ""),
        "period": column.get("period", ""),
        "places": column.get("places"),
        "letter": column.get("letter"),
        "hidden": bool(column.get("hidden")),
    }


def _readable(value: object, places: int | None = None) -> object:
    """A value with the decimals its column shows, or its own where those would hide it."""
    if not isinstance(value, float) or not math.isfinite(value):
        return value
    shown = round(value, places) if places else 0
    return shown or round(value, number_formats.places(value))


def cell_places(column: dict, row: list, names: list[str]) -> int | None:
    """The decimals a cell shows: its displayed text's in a mixed column, else its column's."""
    if column.get("type") != "mixed":
        return column.get("places")
    shown = f"{column['name']}_shown"
    text = row[names.index(shown)] if shown in names else None
    if isinstance(text, str) and re.search(r"\d", text):
        return len(re.sub(r"[^\d.]", "", text).partition(".")[2])
    return None


def _spelled(value: object, column: dict, places: int | None) -> object:
    """A measured value in English notation at the decimals its cell shows, labels as they are."""
    if column["role"] != "value" or not _is_numeric(value):
        return value
    number = _readable(value, places)
    # A value read at its column's decimals keeps them, so 4.0 is not written 4.
    if places and number == round(value, places):
        return notation.spelled(number, places)
    whole = isinstance(number, float) and number.is_integer()
    return notation.spelled(int(number) if whole else number)


def typed(document: dict, card: dict, result: dict, row_meta: dict[str, dict]) -> dict:
    """A direct projection's result with each column's stored role, type and worksheet column."""
    columns = {column["name"]: column for column in card["columns"]}
    described = []
    for name, stored in zip(result["columns"], result["projection"]["columns"], strict=True):
        role = _role(stored, columns)
        column = columns.get(stored[:-6] if role == "shown" else stored or "", {})
        described.append(_described(name, stored, role, column))
    return {
        "mode": "stored",
        "filename": document["filename"],
        "worksheet": card["worksheet"],
        "title": card["title"],
        "page": card.get("page"),
        "columns": described,
        "rows": result["rows"],
        "truncated": result["truncated"],
        "limited": result["limited"],
        "limit": result["projection"]["limit"],
        "row_meta": row_meta,
    }


def _is_numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _origin_column(origin: dict | None, cards: dict[str, dict]) -> dict:
    """The stored column an output reads, found by its table or, unqualified, in one table only."""
    if not origin or not origin.get("column"):
        return {}
    tables = [cards[origin["table"]]] if origin.get("table") in cards else list(cards.values())
    found = [c for card in tables for c in card["columns"] if c["name"] == origin["column"]]
    return found[0] if len(found) == 1 else {}


def _displayed_value(origin: dict | None, cards: dict[str, dict], texts: list) -> dict:
    """The stored value column whose displayed text an output selects, when all of it is numbers."""
    name = (origin or {}).get("column") or ""
    if not name.endswith("_shown") or (origin or {}).get("aggregate"):
        return {}
    column = _origin_column({**(origin or {}), "column": name[:-6]}, cards)
    shown = [text for text in texts if text is not None]
    if column.get("type") not in VALUE_TYPES or not shown:
        return {}
    if not all(isinstance(text, str) and SHOWN_NUMBER.fullmatch(text) for text in shown):
        return {}
    if column["type"] != "mixed":
        return column
    # A mixed column's cells show their own decimals, which one column carries only when they agree.
    places = {len(text.partition(".")[2]) for text in shown}
    return {**column, "type": "measure", "places": places.pop()} if len(places) == 1 else {}


def computed(
    pairs: dict[str, tuple[dict, dict]], sql: str, result: dict, types: dict[str, str]
) -> dict:
    """A SQL aggregate or expression result, typed from its origins or the call's declared types."""
    cards = {alias: card for alias, (_, card) in pairs.items()}
    origins = result.get("origins") or [None] * len(result["columns"])
    rows = [list(row) for row in result["rows"]]
    described = []
    for index, name in enumerate(result["columns"]):
        origin = origins[index] if index < len(origins) else None
        column = _origin_column(origin, cards)
        # Displayed text that is all numbers is its value column's, read at that column's decimals.
        if not column and (column := _displayed_value(origin, cards, [r[index] for r in rows])):
            for row in rows:
                if row[index] is not None:
                    row[index] = float(row[index].replace(",", ""))
        values = [row[index] for row in rows if row[index] is not None]
        numeric = bool(values) and all(_is_numeric(value) for value in values)
        aggregate = (origin or {}).get("aggregate")
        if aggregate == "count" or (aggregate == "count_star"):
            column = {"type": "count", "label": name.replace("_", " ").capitalize()}
        elif column.get("type") == "mixed" or (numeric and column.get("type") not in VALUE_TYPES):
            column = {key: column.get(key) for key in ("label", "header", "places", "period")}
        declared = types.get(name)
        kind = declared or column.get("type") or ("measure" if numeric else "category")
        role = "value" if numeric and kind in VALUE_TYPES else "label"
        described.append(
            _described(name, None, role, {**column, "type": kind, "letter": None, "hidden": False})
        )
    filenames = list(dict.fromkeys(doc["filename"] for doc, _ in pairs.values()))
    worksheets = list(dict.fromkeys(card["worksheet"] for _, card in pairs.values()))
    return {
        "mode": "computed",
        "sql": sql,
        "filename": filenames[0] if len(filenames) == 1 else ", ".join(filenames),
        "worksheet": worksheets[0] if len(worksheets) == 1 else ", ".join(worksheets),
        "title": next((card["title"] for _, card in pairs.values()), ""),
        "page": next((card.get("page") for _, card in pairs.values()), None),
        "columns": described,
        "rows": rows,
        "truncated": result["truncated"],
        "limited": result["limited"],
        "limit": None,
        "row_meta": {},
    }


async def _attach_shown(
    found: dict, alias: str, row_at: int, rows: list[int], workspace: Workspace
) -> dict:
    """Attach stored companion displayed-text columns for projected value columns that omit them."""
    present = {c["stored"] for c in found["columns"] if c["role"] == "shown" and c.get("stored")}
    missing = [
        c
        for c in found["columns"]
        if c["role"] == "value" and c.get("stored") and f"{c['stored']}_shown" not in present
    ]
    if not missing or not rows:
        return found
    wanted = [f"{c['stored']}_shown" for c in missing]
    added, by_row = await asyncio.to_thread(workspace.row_shown, alias, rows, wanted)
    if not added:
        return found
    by_name = {f"{c['stored']}_shown": c for c in missing}
    for name in added:
        found["columns"].append({**by_name[name], "name": name, "stored": name, "role": "shown"})
    blank = [None] * len(added)
    found["rows"] = [
        [
            *record,
            *(by_row.get(record[row_at], blank) if isinstance(record[row_at], int) else blank),
        ]
        for record in found["rows"]
    ]
    return found


async def _typed(result: dict, offered: dict, workspace: Workspace) -> dict | None:
    """The typed form of a result that projects stored rows, with every returned row's kind."""
    lineage = result["projection"]
    if lineage is None or "_row" not in lineage["columns"]:
        return None
    at = lineage["columns"].index("_row")
    rows = [row[at] for row in result["rows"] if isinstance(row[at], int)]
    meta = await asyncio.to_thread(workspace.row_kinds, lineage["table"], rows)
    found = typed(*offered[lineage["table"]], result, meta)
    return await _attach_shown(found, lineage["table"], at, rows, workspace)


def _columns(card: dict) -> list[Column]:
    return [
        Column("", c["name"], c["header"], c["type"], c["label"], c["unit"], c["period"])
        for c in card["columns"]
    ]


def _unmatched(sql: str, labels: list[str]) -> dict[str, list[str]]:
    """Each text a query filters on that no label matches, with the labels written most like it."""
    found = {}
    for literal in {text.replace("''", "'") for text in TEXT_LITERAL.findall(sql)} - ROW_KINDS:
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


class TableSession:
    """Lazy read-only DuckDB session serving DescribeTable and RunSql for one answer turn."""

    def __init__(self, offered: dict[str, tuple[dict, dict]]) -> None:
        self.offered = offered
        self._workspace: Workspace | None = None

    def describe(self, args: dict) -> tuple[str, bool]:
        """Return full metadata and listed rows for one table alias without loading DuckDB."""
        try:
            alias = DescribeTable.model_validate(args).alias
        except ValidationError as error:
            return f"Error: invalid arguments: {error.errors()[0]['msg']}", True
        if alias not in self.offered:
            return f"Error: no table has the alias {alias}.", True
        document, found = self.offered[alias]
        hidden = {"values", "records"}
        card = {k: v for k, v in found.items() if k not in hidden}
        return json.dumps({"document": document["filename"], **card}, default=str), False

    async def _workspace_ready(self) -> Workspace:
        if self._workspace is not None:
            return self._workspace
        books = {str(d["_id"]) for d, card in self.offered.values() if "passage" not in card}
        files = {doc_id: await storage.get_file(doc_id, "tables") for doc_id in books}
        passages = {
            alias: (_columns(card), card["records"])
            for alias, (_, card) in self.offered.items()
            if "passage" in card
        }
        read = await asyncio.to_thread(database, passages) if passages else b""
        sources = {
            alias: Source(read, alias)
            if "passage" in card
            else Source(files[str(doc["_id"])], card["table"])
            for alias, (doc, card) in self.offered.items()
        }
        self._workspace = await asyncio.to_thread(Workspace, sources)
        return self._workspace

    async def query(
        self, sql: str, results: dict[str, dict], sources: list[dict], types: dict[str, str]
    ) -> dict:
        """One SELECT's typed result, registered under a new source or the passages it reads."""
        workspace = await self._workspace_ready()
        result = await asyncio.to_thread(workspace.run, sql)
        aliases = result["tables"]
        books = [alias for alias in aliases if "passage" not in self.offered[alias][1]]
        passages = sorted({self.offered[a][1]["passage"] for a in aliases if a not in books})
        found = await _typed(result, self.offered, workspace) if len(aliases) == 1 else None
        if found is None:
            found = computed({alias: self.offered[alias] for alias in aliases}, sql, result, types)
        # A query names cells only where it read one worksheet table.
        cells = _cells(result, self.offered[books[0]][1]) if len(aliases) == 1 == len(books) else []
        numbers = [_cite(*self.offered[a], sql, result, cells, sources) for a in books]
        key = f"q{uuid4().hex[:12]}"
        found |= {
            "key": key,
            "sql": sql,
            "tables": aliases,
            "source": (numbers or passages or [None])[0],
            "sources": [*numbers, *passages],
        }
        results[key] = found
        return found

    async def other_spellings(self, found: dict) -> str:
        """What the tables call the values a query filters on, where they write them differently."""
        workspace, labels = await self._workspace_ready(), []
        for alias in found["tables"]:
            for column in self.offered[alias][1]["columns"]:
                if column["type"] in LABEL_TYPES and column["name"] in found["sql"]:
                    labels += await asyncio.to_thread(workspace.labels, alias, column["name"])
        return "; ".join(
            f"no row is labelled '{literal}', but {' and '.join(repr(n) for n in near)} exist"
            for literal, near in _unmatched(found["sql"], labels).items()
        )

    async def run_sql(self, args: dict, results: dict[str, dict], sources: list[dict]) -> str:
        """Execute one read-only DuckDB SELECT for the model and reply with its rows and source."""
        try:
            sql = RunSql.model_validate(args).sql
            found = await self.query(sql, results, sources, {})
            spelled = await self.other_spellings(found)
        except ValidationError as error:
            return f"Error: invalid arguments: {error.errors()[0]['msg']}"
        except QueryError as error:
            return f"Error: {error}"
        except (ValueError, TimeoutError, duckdb.Error, BotoCoreError, ClientError) as error:
            logger.warning("Spreadsheet query failed", exc_info=True)
            return f"Error: {UNAVAILABLE} ({type(error).__name__})"
        columns = found["columns"]
        names = [column["name"] for column in columns]
        reply = {
            "key": found["key"],
            "source": found["source"],
            "mode": found["mode"],
            "columns": [column["name"] for column in columns],
            "rows": [
                [
                    _spelled(v, column, cell_places(column, row, names))
                    for v, column in zip(row, columns, strict=True)
                ]
                for row in found["rows"]
            ],
            "truncated": found["truncated"],
        }
        if notes := [note for note in (LEFT_OUT if found["limited"] else "", spelled) if note]:
            reply["note"] = " ".join(notes)
        return json.dumps(reply, ensure_ascii=False, default=str)

    async def close(self) -> None:
        """Stop any running query and close the DuckDB workspace safely through cancellation."""
        if self._workspace is not None:
            workspace = self._workspace
            self._workspace = None
            await finish(asyncio.to_thread(workspace.close))
