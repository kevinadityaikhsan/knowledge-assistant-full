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
from knowledge_assistant.tables.sandbox import MAX_RESULT_ROWS, QueryError, Source, Workspace
from knowledge_assistant.tables.store import database
from knowledge_assistant.tables.structure import VALUE_TYPES, Column

logger = logging.getLogger(__name__)

UNAVAILABLE = "The spreadsheet tables could not be queried."
# Rows of a result its model reads, where a visual draws all it holds.
READ_ROWS = 100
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
UNREAD = (
    "These are the first {read} of {held} rows, and a visual of this query draws them all. Compute "
    "in SQL what you state of the rest."
)
ROUNDED = (
    "Values are shown at the decimals the sheet shows, rounded from the exact values the table "
    "holds: work out any difference, sum or ratio of them in SQL, as rounded values can give "
    "another result."
)
UNDRAWN = (
    f"The query returns more than {MAX_RESULT_ROWS} rows, which no visual can draw. Aggregate, "
    "filter or rank them in SQL before showing them."
)

TABLE_GUIDANCE = """## Tables (DescribeTable, RunSql)
`available_tables` lists the tables this answer can query: workbook tables (`a1`, `a2`, ...) and
tables read from the numbered passages (`p1`, `p2`, ...). Each lists its columns with their type,
label, unit and period, and the first ones list their rows by label. Every table has:
- `_row`, the row number; `row_kind`, `'data'`, `'subtotal'` or `'total'`, always `'data'` in a
  `p` table, whose totals only their labels name; `row_group`, the group
  label of sectioned rows; `row_hidden`, whether the sheet's author hid the row, which totals count
  and lists and charts leave out unless the question asks for it; `row_unit`, each row's unit
  (percent, count, amount or measure) in a table with a mixed column.
- label columns, and value columns paired with `<name>_shown`, their displayed text.
Call DescribeTable only when a brief leaves the rows or columns unclear. RunSql runs one
read-only DuckDB SELECT to look up or compute a value, and returns a numbered source to cite as
[N]:
- Select `_row`, label columns and stored value columns directly, without expressions, so each
  value keeps its cell and displayed text.
- A table whose measures span periods holds a row per `period`.
- Match a label or period exactly as the brief writes it (`= 'ENGLAND'`), as a pattern can match
  other labels too. Use ILIKE only to find a label the brief does not list.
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
        for row in result["rows"][:READ_ROWS]
    ]
    if len(result["rows"]) > READ_ROWS:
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
    columns = {column["name"]: column for column in card["columns"]}
    read = [o["column"] for o in result.get("origins") or [] if o and o.get("column") in columns]
    return cited_cells.query_cells(
        result.get("read_rows"), [columns[name] for name in dict.fromkeys(read)]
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
        "role": role,
        "type": column.get("type") or ("category" if role == "label" else ""),
        "label": "Group" if stored == "row_group" else column.get("label", ""),
        "unit": column.get("unit", ""),
        "period": column.get("period", ""),
        "places": column.get("places"),
        "letter": column.get("letter"),
        "parent": column.get("parent", ""),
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


def typed(card: dict, result: dict, row_meta: dict[str, dict]) -> dict:
    """A direct projection's result with each column's stored role, type and worksheet column."""
    columns = {column["name"]: column for column in card["columns"]}
    selected = set(result["projection"]["columns"])
    rows = [list(row) for row in result["rows"]]
    described = []
    for index, (name, stored) in enumerate(
        zip(result["columns"], result["projection"]["columns"], strict=True)
    ):
        role = _role(stored, columns)
        column = columns.get(stored[:-6] if role == "shown" else stored or "", {})
        role, column = _unpaired(role, column, stored, selected, card, rows, index)
        described.append(_described(name, stored, role, column))
    return {
        "mode": "stored",
        "columns": described,
        "rows": rows,
        "truncated": result["truncated"],
        "limited": result["limited"],
        "sorted_by": result["sorted_by"],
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


def _unpaired(
    role: str, column: dict, stored: str | None, selected: set, card: dict, rows: list, at: int
) -> tuple[str, dict]:
    """Displayed text without its value column, or an expression, typed as computed results are."""
    texts = [row[at] for row in rows if row[at] is not None]
    alone = role == "shown" and stored[:-6] not in selected
    if alone and (found := _displayed_value({"column": stored}, {"": card}, texts)):
        _as_numbers(rows, at)
        return "value", found
    numeric = bool(texts) and all(_is_numeric(text) for text in texts)
    if role == "other" and numeric:
        return "value", {"type": "measure"}
    return role, column


def _as_numbers(rows: list[list], index: int) -> None:
    """Displayed text that is all numbers read as its value column's numbers, at its decimals."""
    for row in rows:
        if row[index] is not None:
            row[index] = float(row[index].replace(",", ""))


def _repeated(rows: list[list], origins: list[dict | None], index: int) -> bool:
    """Whether an output shows the numbers another output of its stored column already holds."""

    def same(text: str | None, value: object) -> bool:
        if text is None:
            return value is None
        places = len(text.partition(".")[2])
        return _is_numeric(value) and round(value, places) == float(text.replace(",", ""))

    # Two outputs of one column can come from different rows, as in a join of two periods.
    stored = origins[index]["column"].removesuffix("_shown")
    held = [
        at for at, origin in enumerate(origins) if origin == {**origins[index], "column": stored}
    ]
    return any(all(same(row[index], row[at]) for row in rows) for at in held)


def computed(cards: dict[str, dict], result: dict) -> dict:
    """A SQL aggregate or expression result, typed from its origins."""
    origins = result.get("origins") or [None] * len(result["columns"])
    rows = [list(row) for row in result["rows"]]
    described = []
    for index, name in enumerate(result["columns"]):
        origin = origins[index] if index < len(origins) else None
        column = _origin_column(origin, cards)
        shown = {} if column else _displayed_value(origin, cards, [r[index] for r in rows])
        if shown and _repeated(rows, origins, index):
            described.append(_described(name, None, "shown", shown))
            continue
        if shown:
            column = shown
            _as_numbers(rows, index)
        values = [row[index] for row in rows if row[index] is not None]
        numeric = bool(values) and all(_is_numeric(value) for value in values)
        aggregate = (origin or {}).get("aggregate")
        if aggregate == "count":
            column = {"type": "count", "label": name.replace("_", " ").capitalize()}
        elif column.get("type") == "mixed" or (numeric and column.get("type") not in VALUE_TYPES):
            column = {key: column.get(key) for key in ("label", "places", "period")}
        kind = column.get("type") or ("measure" if numeric else "category")
        role = "value" if numeric and kind in VALUE_TYPES else "label"
        if (origin or {}).get("column") == "_row" and not aggregate:
            role = "row"
        described.append(_described(name, None, role, {**column, "type": kind, "letter": None}))
    return {
        "mode": "computed",
        "columns": described,
        "rows": rows,
        "truncated": result["truncated"],
        "limited": result["limited"],
        "sorted_by": result["sorted_by"],
        "row_meta": {},
    }


def _beside(lineage: dict, card: dict) -> list[str]:
    """The row number and displayed texts a projection leaves out, which type its cells."""
    values = {c["name"] for c in card["columns"] if c["type"] in VALUE_TYPES}
    wanted = ["_row", *(f"{name}_shown" for name in lineage["columns"] if name in values)]
    return [name for name in wanted if name not in lineage["columns"]]


def _labelled(found: dict) -> int:
    """How many rows of a result its labels tell apart."""
    labels = [at for at, column in enumerate(found["columns"]) if column["role"] == "label"]
    return len({tuple(row[at] for at in labels) for row in found["rows"]})


async def _typed(result: dict, offered: dict, workspace: Workspace) -> dict | None:
    """The typed form of a result that projects stored rows, with every returned row's kind."""
    lineage = result["projection"]
    if lineage is None or "_row" not in lineage["columns"]:
        return None
    at = lineage["columns"].index("_row")
    rows = [row[at] for row in result["rows"] if isinstance(row[at], int)]
    meta = await asyncio.to_thread(workspace.row_kinds, lineage["table"], rows)
    return typed(offered[lineage["table"]][1], result, meta)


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


def _skipped(found: dict, cards: list[dict], results: dict[str, dict]) -> str:
    """The periods a query names only the two sides of, which no result of the answer holds."""
    read = {str(cell) for result in results.values() for row in result["rows"] for cell in row}
    for column in (c for card in cards for c in card["columns"] if c["type"] == "period"):
        periods = column.get("values") or []
        named = [f"'{period}'" in found["sql"] for period in periods]
        ranged = re.search(
            rf'\b{re.escape(column["name"])}"?\s*(between\b|[<>])', found["sql"], re.I
        )
        if ranged or sum(named) < 2:
            continue
        inside = range(named.index(True), len(named) - named[::-1].index(True))
        missing = [periods[n] for n in inside if not named[n] and periods[n] not in read]
        if missing:
            listed = " and ".join(filter(None, [", ".join(missing[:-1]), missing[-1]]))
            return f"The table also holds {listed}, which a trend over these periods shows."
    return ""


def _rounded(found: dict) -> str:
    """A note when a reply shows stored values rounded from the values the table holds."""
    names = [column["name"] for column in found["columns"]]
    rounded = found["mode"] == "stored" and any(
        column["role"] == "value"
        and _is_numeric(value)
        and (places := cell_places(column, row, names)) is not None
        and round(value, places) != value
        for row in found["rows"][:READ_ROWS]
        for value, column in zip(row, found["columns"], strict=True)
    )
    return ROUNDED if rounded else ""


def _left_out(found: dict) -> str:
    """Which rows of a result its model does not read, and what it can do about them."""
    if found["truncated"]:
        return UNDRAWN
    held = len(found["rows"])
    unread = UNREAD.format(read=READ_ROWS, held=held) if held > READ_ROWS else ""
    return " ".join(filter(None, [unread, LEFT_OUT if found["limited"] else ""]))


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

    async def _widened(self, sql: str, names: list[str], result: dict) -> tuple[dict, dict | None]:
        """A projection's result with more of its rows' stored columns, and its typed form."""
        workspace = await self._workspace_ready()
        if names:
            result = await asyncio.to_thread(workspace.beside, sql, names) or result
        return result, await _typed(result, self.offered, workspace)

    async def _kept_places(self, found: dict, result: dict, alias: str) -> None:
        """Gives a sum or difference of stored values the decimals their cells show."""
        values = {c["name"] for c in self.offered[alias][1]["columns"] if c["type"] in VALUE_TYPES}
        rows = [row for row, _ in result.get("read_rows") or []]
        workspace = await self._workspace_ready()
        for column, origin in zip(found["columns"], result.get("origins") or [], strict=False):
            read = {name for _, name in (origin or {}).get("operands") or []}
            if column["role"] != "value" or not rows or not read or not read <= values:
                continue
            places = await asyncio.to_thread(workspace.shown_places, alias, sorted(read), rows)
            if len(places) == 1:
                column["places"] = places.pop()

    async def query(self, sql: str, results: dict[str, dict], sources: list[dict]) -> dict:
        """One SELECT's typed result, registered under a new source or the passages it reads."""
        workspace = await self._workspace_ready()
        result = await asyncio.to_thread(workspace.run, sql)
        aliases = result["tables"]
        books = [alias for alias in aliases if "passage" not in self.offered[alias][1]]
        passages = sorted({self.offered[a][1]["passage"] for a in aliases if a not in books})
        lineage = result["projection"]
        found = None
        if len(aliases) == 1 and lineage:
            missing = _beside(lineage, self.offered[aliases[0]][1])
            result, found = await self._widened(sql, missing, result)
            if (
                found
                and "row_group" not in lineage["columns"]
                and _labelled(found) < len(found["rows"])
            ):
                grouped, named = await self._widened(sql, [*missing, "row_group"], result)
                # Only a group that tells alike rows apart is worth a column.
                if named and _labelled(named) > _labelled(found):
                    result, found = grouped, named
        if found is None:
            found = computed({alias: self.offered[alias][1] for alias in aliases}, result)
            if len(aliases) == 1:
                await self._kept_places(found, result, aliases[0])
        # A query names cells only where it read one worksheet table.
        cells = _cells(result, self.offered[books[0]][1]) if len(aliases) == 1 == len(books) else []
        numbers = [_cite(*self.offered[a], sql, result, cells, sources) for a in books]
        key = f"q{uuid4().hex[:12]}"
        found |= {
            "key": key,
            "sql": sql,
            "tables": aliases,
            "source": (numbers or passages or [None])[0],
        }
        results[key] = found
        return found

    async def other_spellings(self, found: dict) -> str:
        """What the tables call the values a query filters on that name none of their rows."""
        workspace, labels = await self._workspace_ready(), []
        for alias in found["tables"]:
            columns = self.offered[alias][1]["columns"]
            names = [column["name"] for column in columns if column["type"] in LABEL_TYPES]
            # Every table also holds each row's group, which a query can filter on.
            for name in [*names, "row_group"]:
                if name in found["sql"]:
                    labels += await asyncio.to_thread(workspace.labels, alias, name)
        return "; ".join(
            f"no row is labelled '{literal}', but {' and '.join(repr(n) for n in near)} exist"
            for literal, near in _unmatched(found["sql"], labels).items()
        )

    async def run_sql(self, args: dict, results: dict[str, dict], sources: list[dict]) -> str:
        """Execute one read-only DuckDB SELECT for the model and reply with its rows and source."""
        try:
            sql = RunSql.model_validate(args).sql
            found = await self.query(sql, results, sources)
            spelled = await self.other_spellings(found)
            skipped = _skipped(found, [self.offered[a][1] for a in found["tables"]], results)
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
                for row in found["rows"][:READ_ROWS]
            ],
            "truncated": len(found["rows"]) > READ_ROWS,
        }
        notes = [_left_out(found), _rounded(found), spelled, skipped]
        if notes := [note for note in notes if note]:
            reply["note"] = " ".join(notes)
        return json.dumps(reply, ensure_ascii=False, default=str)

    async def close(self) -> None:
        """Stop any running query and close the DuckDB workspace safely through cancellation."""
        if self._workspace is not None:
            workspace = self._workspace
            self._workspace = None
            await finish(asyncio.to_thread(workspace.close))
