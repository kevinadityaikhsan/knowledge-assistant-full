"""Read-only SQL over the offered tables, with each result typed, rounded and cited."""

import asyncio
import html
import json
import logging
import re
from collections.abc import Iterable
from uuid import uuid4

import duckdb
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, Field, ValidationError

from knowledge_assistant.clients import storage
from knowledge_assistant.shared.tasks import finish
from knowledge_assistant.tables import cited_cells, display, query_labels
from knowledge_assistant.tables.sandbox import MAX_RESULT_ROWS, QueryError, Source, Workspace
from knowledge_assistant.tables.store import database
from knowledge_assistant.tables.structure import VALUE_TYPES, Column

logger = logging.getLogger(__name__)

UNAVAILABLE = "The spreadsheet tables could not be queried."
# Rows of a result its model reads, where a visual draws all it holds.
READ_ROWS = 100
META = {"row_kind", "row_hidden", "row_unit"}
LABEL_TYPES = ("category", "ordinal", "period", "text")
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
    "Values are shown at the decimals the sheet shows, or more where values that differ would "
    "look equal, rounded from the exact values the table holds: work out any difference, sum or "
    "ratio of them in SQL, as rounded values can give another result."
)
UNDRAWN = (
    f"The query returns more than {MAX_RESULT_ROWS} rows, which no visual can draw. Aggregate, "
    "filter or rank them in SQL before showing them."
)

TABLE_COLUMNS = """Every table has:
- `_row`, the row number; `row_kind`, `'data'`, `'subtotal'` or `'total'`, always `'data'` in a
  `p` table, whose totals only their labels name; `row_group`, the group
  label of sectioned rows; `row_hidden`, whether the sheet's author hid the row, which totals count
  and lists and charts leave out unless the question asks for it; `row_unit`, each row's unit
  (percent, count, amount or measure) in a table with a mixed column.
- label columns, and value columns paired with `<name>_shown`, their displayed text."""
QUERY_RULES = """- A table whose measures span periods holds a row per `period`.
- Match a label or period exactly as the brief writes it (`= 'ENGLAND'`), as a pattern can match
  other labels too. Use ILIKE only to find a label the brief does not list.
- Compute aggregates, joins, ratios and every difference the answer states, as percentages or
  percentage points, in SQL. A subtotal or total row repeats the figures of the rows it holds, so
  leave it out (`row_kind = 'data'`) unless the question asks for it or those rows hold no value
  in the column read, as it alone then gives the figure."""
TABLE_GUIDANCE = f"""## Tables (DescribeTable, RunSql)
`available_tables` lists the tables this answer can query: workbook tables (`a1`, `a2`, ...) and
tables read from the numbered passages (`p1`, `p2`, ...). Each lists its columns with their type,
label, unit and period, and the first ones list their rows by label. {TABLE_COLUMNS}
Call DescribeTable only when a brief leaves the rows or columns unclear. RunSql runs one
read-only DuckDB SELECT to look up or compute a value, and returns `sources`, the number of each
table's source by the table's alias, to cite as [N] for every table a stated value was read from:
- Select `_row`, label columns and stored value columns directly, without expressions, so each
  value keeps its cell and displayed text.
{QUERY_RULES}
- Never state a table number that no query or passage returned."""


class DescribeTable(BaseModel):
    """Inspect every column, group, note and listed row of one available table."""

    alias: str = Field(pattern=r"^[ap][0-9]+$")


class RunSql(BaseModel):
    """Run one read-only DuckDB SELECT over the available tables by alias."""

    sql: str = Field(max_length=4000)


def _row(name: str, cells: Iterable[str]) -> str:
    written = (html.escape(cell, quote=False) for cell in cells)
    return "<tr>" + "".join(f"<{name}>{cell}</{name}>" for cell in written) + "</tr>"


def _source(document: dict, card: dict, sql: str, result: dict, cells: list[str] | None) -> dict:
    rows = [
        _row("td", ("" if value is None else str(display.readable(value)) for value in row))
        for row in result["rows"][:READ_ROWS]
    ]
    more = "<p>(more rows not shown)</p>" if len(result["rows"]) > READ_ROWS else ""
    notes = " ".join(card["notes"][:5])
    named = f"{card['title']} ({card['worksheet']}, {card['cell_range']}). {card['description']}"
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
        "text": "\n".join(
            [
                f"<p>{html.escape(named, quote=False)}</p>",
                f"<p>Notes: {html.escape(notes, quote=False)}</p>",
                "<p>Verified SQL over the native workbook:</p>",
                f"<p>{html.escape(sql, quote=False)}</p>",
                "<p>Result:</p>",
                f"<table>{_row('th', result['columns'])}{''.join(rows)}</table>{more}",
            ]
        ),
    }


def _cite(
    document: dict,
    card: dict,
    sql: str,
    result: dict,
    cells: list[str] | None,
    sources: list[dict],
) -> int:
    """The number of a worksheet's query source, which every query on it in one answer shares."""
    found = _source(document, card, sql, result, cells)
    place = (found["document_id"], found["worksheet"])
    for number, source in enumerate(sources, 1):
        if source.get("queried") and (source["document_id"], source["worksheet"]) == place:
            source["text"] += "\n\n" + found["text"]
            source["cells"] = cited_cells.together(source["cells"], cells)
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
    numeric = bool(texts) and all(display.is_numeric(text) for text in texts)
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
        return display.is_numeric(value) and round(value, places) == float(text.replace(",", ""))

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
        numeric = bool(values) and all(display.is_numeric(value) for value in values)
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


def _rounded(found: dict) -> str:
    """A note when a reply shows stored values rounded from the values the table holds."""
    names = [column["name"] for column in found["columns"]]
    rounded = found["mode"] == "stored" and any(
        column["role"] == "value"
        and display.is_numeric(value)
        and (places := display.cell_places(column, row, names)) is not None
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
        # Each note on a label is told once in an answer.
        self._told: set[str] = set()

    def describe(self, args: dict) -> tuple[str, bool]:
        """Return full metadata and listed rows for one table alias without loading DuckDB."""
        try:
            alias = DescribeTable.model_validate(args).alias
        except ValidationError as error:
            return f"Error: invalid arguments: {error.errors()[0]['msg']}", True
        if alias not in self.offered:
            return f"Error: no table has the alias {alias}.", True
        document, found = self.offered[alias]
        hidden = {"row_labels", "records"}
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

    async def _zeros(self, result: dict, alias: str) -> dict[tuple[str, ...], list[str]]:
        """The counts at 0 beside a rate of 0 the query reads without reading any count."""
        types = {c["name"]: c["type"] for c in self.offered[alias][1]["columns"]}
        outputs = [origin["column"] for origin in result["origins"] if origin and origin["column"]]
        read = dict.fromkeys(
            name.removesuffix("_shown") for name in (*outputs, result["sorted_by"])
        )
        rates = [name for name in read if types.get(name) in ("percent", "measure")]
        counts = [name for name, kind in types.items() if kind == "count"]
        # shortcut: a query that aggregates over 100 rows is checked in its first 101 alone.
        rows = result["read_rows"]
        if not (rates and counts and rows) or not read.keys().isdisjoint(counts):
            return {}
        named = [name for name, kind in types.items() if kind in LABEL_TYPES]
        named = [name for name in named if name in read] or named
        workspace = await self._workspace_ready()
        return await asyncio.to_thread(workspace.zeros, alias, named, rates, counts, rows)

    async def query(self, sql: str, results: dict[str, dict], sources: list[dict]) -> dict:
        """One SELECT's typed result, registered under a new source or the passages it reads."""
        workspace = await self._workspace_ready()
        result = await asyncio.to_thread(workspace.run, sql)
        aliases = result["tables"]
        books = [alias for alias in aliases if "passage" not in self.offered[alias][1]]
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
        zeros = await self._zeros(result, aliases[0]) if len(aliases) == 1 else {}
        # A query names cells only where it read one worksheet table.
        cells = _cells(result, self.offered[books[0]][1]) if len(aliases) == 1 == len(books) else []
        cells = cells if result["rows"] else None
        # The model cites each value by the table it was read from, which only its alias tells.
        numbers = {alias: self.offered[alias][1].get("passage") for alias in aliases}
        marked = []
        for alias in books:
            document, card = self.offered[alias]
            notes = query_labels.marked(sql, result["rows"][:READ_ROWS], card)
            noted = {**card, "notes": [*notes, *card["notes"]]}
            numbers[alias] = _cite(document, noted, sql, result, cells, sources)
            marked += [note for note in notes if note not in self._told]
            self._told.update(notes)
        key = f"q{uuid4().hex[:12]}"
        found |= {
            "key": key,
            "sql": sql,
            "tables": aliases,
            "sources": numbers,
            "wholes": result["wholes"],
            "missed": result["missed"],
            "over": result["over"],
            "blocked": result["blocked"],
            "zeros": zeros,
            "marked": " ".join(marked),
        }
        results[key] = found
        return found

    async def unlabelled(self, found: dict) -> str:
        """The values a query filters on that name none of the offered tables' rows."""
        workspace, labels = await self._workspace_ready(), []
        for alias in found["tables"]:
            columns = self.offered[alias][1]["columns"]
            names = [column["name"] for column in columns if column["type"] in LABEL_TYPES]
            # Every table also holds each row's group, which a query can filter on.
            for name in [*names, "row_group"]:
                if name in found["sql"]:
                    labels += await asyncio.to_thread(workspace.labels, alias, name)
        return query_labels.unlabelled(found["sql"], labels)

    async def run_sql(self, args: dict, results: dict[str, dict], sources: list[dict]) -> str:
        """Execute one read-only DuckDB SELECT for the model and reply with its rows and source."""
        try:
            sql = RunSql.model_validate(args).sql
            found = await self.query(sql, results, sources)
            unnamed = await self.unlabelled(found)
            cards = [self.offered[a][1] for a in found["tables"]]
            skipped = query_labels.skipped(found["sql"], cards, results)
        except ValidationError as error:
            return f"Error: invalid arguments: {error.errors()[0]['msg']}"
        except QueryError as error:
            return f"Error: {error}"
        except (ValueError, TimeoutError, duckdb.Error, BotoCoreError, ClientError) as error:
            logger.warning("Spreadsheet query failed", exc_info=True)
            return f"Error: {UNAVAILABLE} ({type(error).__name__})"
        columns = found["columns"]
        names = [column["name"] for column in columns]
        read = found["rows"][:READ_ROWS]
        decimals = display.places(columns, read, names)
        reply = {
            "key": found["key"],
            "sources": found["sources"],
            "mode": found["mode"],
            "columns": [column["name"] for column in columns],
            "rows": [
                [
                    display.spelled(v, column, p)
                    for v, column, p in zip(row, columns, places, strict=True)
                ]
                for row, places in zip(read, decimals, strict=True)
            ],
            "truncated": len(found["rows"]) > READ_ROWS,
        }
        notes = [
            query_labels.unmet(found["blocked"]),
            *query_labels.apart(found),
            query_labels.empty(found["zeros"]),
            _left_out(found),
            _rounded(found),
            unnamed,
            skipped,
            found["marked"],
        ]
        if notes := [note for note in notes if note]:
            reply["note"] = " ".join(notes)
        return json.dumps(reply, ensure_ascii=False, default=str)

    async def close(self) -> None:
        """Stop any running query and close the DuckDB workspace safely through cancellation."""
        if self._workspace is not None:
            workspace = self._workspace
            self._workspace = None
            await finish(asyncio.to_thread(workspace.close))
