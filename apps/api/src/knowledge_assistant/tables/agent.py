"""Spreadsheet discovery and read-only DuckDB query sessions for grounded chat answers."""

import asyncio
import json
import logging
import math
import re
from uuid import uuid4

import duckdb
import httpx
import openai
from botocore.exceptions import BotoCoreError, ClientError
from bson import ObjectId
from pydantic import BaseModel, Field, ValidationError

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.embedding import embed_query
from knowledge_assistant.clients.llm import is_budget_error
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.shared.tasks import finish
from knowledge_assistant.tables.sandbox import QueryError, Source, Workspace
from knowledge_assistant.tables.store import phrase

logger = logging.getLogger(__name__)

MAX_DOCUMENTS = 100
MAX_TABLES = 6
# A worksheet or title shorter than this is too short to count as named by a question.
MIN_NAME_CHARS = 2
UNAVAILABLE = "The spreadsheet tables could not be queried."

TABLE_GUIDANCE = """## Document tables (DescribeTable, RunSql)
`available_tables` lists workbook aliases (`a1`, `a2`, ...) and passage tables (`p1`, `p2`, ...)
with semantic types and labels. Every table has:
- `_row`: source row number; `row_kind`: `'data'`, `'subtotal'` or `'total'`;
  `row_group`: group label when rows belong to sections; `row_hidden`: whether the sheet hides
  the row (and column metadata `hidden: true` marks hidden columns).
- `row_unit`: the unit of a row in a table with mixed measures.
- label columns (text) and numeric value columns paired with `<name>_shown` displayed text.
Call `DescribeTable` to inspect full columns, groups, notes and sample rows before writing SQL
when a table's structure is not already clear. Call `RunSql` with one read-only DuckDB SELECT:
- For direct comparisons, trends or row lookups from one table, select `_row`, label columns and
  stored value columns directly (`SELECT _row, ... FROM a1 WHERE ...`) without wrapping them in
  expressions so each value keeps its exact worksheet cell address and displayed text.
- For aggregations (`COUNT`, `SUM`, `AVG`, `GROUP BY`), ratios or cross-table joins, compute in
  SQL and leave out subtotal and total rows (`row_kind = 'data'`) unless the question asks for
  them.
- For trends across a range of periods, select every ordered intermediate period column rather
  than only start and end endpoints. For breakdowns of a parent category, query its component or
  subcategory rows rather than only the parent total.
- Each successful `RunSql` call returns a numbered `source` (`N`) for citations in prose."""


class DescribeTable(BaseModel):
    """Inspect every column, group, note and sample row of one candidate table."""

    alias: str = Field(pattern=r"^[ap][0-9]+$")


class RunSql(BaseModel):
    """Run one read-only DuckDB SELECT over candidate tables by alias."""

    sql: str = Field(max_length=4000)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / ((math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))) or 1)


def names(question: str, name: str) -> bool:
    """Whether the question names this worksheet or title as a whole word sequence."""
    name = name.strip().lower()
    if len(name) < MIN_NAME_CHARS:
        return False
    return re.search(rf"(?<![\w.]){re.escape(name)}(?!\w|\.\d)", question.lower()) is not None


def mentions(question: str, values: list[str]) -> bool:
    """Whether the question names one of a table's label values, word for word."""
    text = f" {phrase(question)} "
    return any(f" {value} " in text for value in values)


async def candidates(question: str, found: list[dict]) -> list[tuple[dict, dict]]:
    """Up to MAX_TABLES tables, named ones first, then those with a named row, then the closest."""
    pairs = [(document, card) for document in found for card in document.get("tables", [])]
    if not pairs:
        return []
    vector = await embed_query(question)

    def rank(pair: tuple[dict, dict]) -> tuple[bool, bool, float]:
        card = pair[1]
        named = names(question, card["worksheet"]) or names(question, card["title"])
        return named, mentions(question, card["values"]), _cosine(vector, card["embedding"])

    return sorted(pairs, key=rank, reverse=True)[:MAX_TABLES]


def brief(alias: str, document: dict, card: dict, *, include_labels: bool = False) -> dict:
    """Compact candidate table summary shown to the answering model."""
    return {
        "alias": alias,
        "document": document["filename"],
        "title": card["title"],
        "worksheet": card["worksheet"],
        "description": card["description"],
        "rows": card["rows"],
        "columns": [
            {
                key: column[key]
                for key in ("name", "type", "label", "unit", "period", "hidden")
                if column.get(key)
            }
            for column in card["columns"]
        ],
        "groups": card["groups"][:20],
        **({"row_labels": card.get("row_labels", [])} if include_labels else {}),
        **({"row_units": card["row_units"]} if card.get("row_units") else {}),
    }


def _scope(state: dict) -> dict:
    """The indexed documents with tables that the question's spaces and documents allow."""
    query: dict = {
        "status": "indexed",
        "tables.0": {"$exists": True},
        "space_id": {"$in": state["space_ids"]},
    }
    if state.get("document_ids"):
        query["_id"] = {"$in": [ObjectId(i) for i in state["document_ids"]]}
    return query


async def discover(state: dict) -> tuple[list[dict], dict[str, tuple[dict, dict]], str | None]:
    """Rank up to MAX_TABLES candidate spreadsheet tables in scope without downloading files."""
    found = await documents.find(
        _scope(state), {"filename": 1, "tables": 1}, limit=MAX_DOCUMENTS + 1
    ).to_list()
    if len(found) > MAX_DOCUMENTS:
        return (
            [],
            {},
            f"Narrow the selected spaces/documents to at most {MAX_DOCUMENTS} spreadsheets.",
        )
    if not found:
        return [], {}, None
    try:
        chosen = await candidates(state["analysis"].question, found)
    except (ValueError, TimeoutError, httpx.HTTPError, openai.OpenAIError) as error:
        if is_budget_error(error):
            raise
        logger.warning("Spreadsheet tables could not be ranked", exc_info=True)
        return [], {}, UNAVAILABLE
    prior = {
        (item["document_id"], item["table"]): item["alias"]
        for view in state.get("current_visual", [])
        for item in view["tables"]
        if item["alias"].startswith("a")
    }
    offered = {
        prior[str(doc["_id"]), card["table"]]: (doc, card)
        for doc in found
        for card in doc["tables"]
        if (str(doc["_id"]), card["table"]) in prior
    }
    aliases = (
        f"a{n}" for n in range(1, MAX_TABLES + len(prior) + 1) if f"a{n}" not in prior.values()
    )
    for doc, card in chosen:
        if len(offered) >= MAX_TABLES:
            break
        if (str(doc["_id"]), card["table"]) not in prior:
            offered[next(aliases)] = (doc, card)
    briefs = [
        brief(alias, doc, card, include_labels=index < 2)
        for index, (alias, (doc, card)) in enumerate(offered.items())
    ]
    return briefs, offered, None


def _source(document: dict, card: dict, sql: str, result: dict) -> dict:
    lines = [" | ".join(result["columns"])]
    lines += [
        " | ".join("" if value is None else str(value) for value in row) for row in result["rows"]
    ]
    if result["truncated"]:
        lines.append("(more rows not shown)")
    if passage := card.get("passage"):
        return dict(passage)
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
        "text": f"{card['title']} ({card['worksheet']}, {card['cell_range']}). "
        f"{card['description']}\nNotes: {notes}\nVerified SQL over the native workbook:\n{sql}\n"
        "Result:\n" + "\n".join(lines),
    }


def _kind(stored: str | None, columns: dict[str, dict]) -> str:
    if stored == "_row":
        return "row"
    if stored == "row_group":
        return "label"
    if stored and stored.endswith("_shown") and stored[:-6] in columns:
        return "shown"
    return columns.get(stored or "", {}).get("kind", "other")


def typed(document: dict, card: dict, result: dict, row_meta: dict[str, dict]) -> dict:
    """A direct projection's result with each column's stored kind, header and worksheet column."""
    columns = {column["name"]: column for column in card["columns"]}
    described = []
    for name, stored in zip(result["columns"], result["projection"]["columns"], strict=True):
        kind = _kind(stored, columns)
        column = columns.get(stored[:-6] if kind == "shown" else stored or "", {})
        described.append(
            {
                "name": name,
                "stored": stored,
                "kind": kind,
                "header": "Group" if stored == "row_group" else column.get("header", ""),
                "letter": column.get("letter"),
                "unit": column.get("unit", ""),
                "type": column.get("type", "category" if kind == "label" else "text"),
                "label": column.get("label", "Group" if stored == "row_group" else name),
                "period": column.get("period"),
                "hidden": bool(column.get("hidden")),
            }
        )
    return {
        "mode": "stored",
        "filename": document["filename"],
        "worksheet": card["worksheet"],
        "provenance": "passage" if card.get("passage") else "cells",
        "columns": described,
        "rows": result["rows"],
        "truncated": result["truncated"],
        "limit": result["projection"]["limit"],
        "row_meta": row_meta,
    }


def _is_numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def computed(pairs: list[tuple[dict, dict]], sql: str, result: dict) -> dict:
    """A verified SQL aggregate or expression result with inferred label and value columns."""
    described = []
    stored = (
        {column["name"]: column for column in pairs[0][1]["columns"]} if len(pairs) == 1 else {}
    )
    for index, name in enumerate(result["columns"]):
        values = [row[index] for row in result["rows"] if row[index] is not None]
        is_val = bool(values) and all(_is_numeric(value) for value in values)
        expression = result["expressions"][index]
        column = stored.get(expression, {})
        semantic = (
            "count"
            if expression == "count(*)"
            else column.get("type", "measure" if is_val else "text")
        )
        described.append(
            {
                "name": name,
                "stored": None,
                "kind": "value" if is_val or expression == "count(*)" else "label",
                "header": name,
                "letter": None,
                "type": semantic,
                "label": column.get("label", name),
                "unit": "count" if semantic == "count" else column.get("unit", ""),
                "period": column.get("period"),
                "hidden": False,
            }
        )
    filenames = list(dict.fromkeys(doc["filename"] for doc, _ in pairs))
    worksheets = list(dict.fromkeys(card["worksheet"] for _, card in pairs if card["worksheet"]))
    return {
        "mode": "computed",
        "sql": sql,
        "filename": filenames[0] if len(filenames) == 1 else ", ".join(filenames),
        "worksheet": worksheets[0] if len(worksheets) == 1 else ", ".join(worksheets),
        "columns": described,
        "rows": result["rows"],
        "truncated": result["truncated"],
        "limit": None,
        "row_meta": {},
    }


async def _attach_shown(
    found: dict, alias: str, row_at: int, rows: list[int], workspace: Workspace
) -> dict:
    """Attach stored companion displayed-text columns for projected value columns that omit them."""
    present = {c["stored"] for c in found["columns"] if c["kind"] == "shown" and c.get("stored")}
    missing = [
        c
        for c in found["columns"]
        if c["kind"] == "value" and c.get("stored") and f"{c['stored']}_shown" not in present
    ]
    if not missing or not rows:
        return found
    wanted = [f"{c['stored']}_shown" for c in missing]
    added, by_row = await asyncio.to_thread(workspace.row_shown, alias, rows, wanted)
    if not added:
        return found
    by_name = {f"{c['stored']}_shown": c for c in missing}
    for name in added:
        col = by_name[name]
        found["columns"].append(
            {
                "name": name,
                "stored": name,
                "kind": "shown",
                "header": col.get("header", ""),
                "letter": col.get("letter"),
                "unit": col.get("unit", ""),
                "type": col.get("type"),
                "label": col.get("label"),
                "period": col.get("period"),
                "hidden": bool(col.get("hidden")),
            }
        )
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


class TableSession:
    """Lazy read-only DuckDB session serving DescribeTable and RunSql for one answer turn."""

    def __init__(self, offered: dict[str, tuple[dict, dict]]) -> None:
        self.offered = offered
        self._workspace: Workspace | None = None

    def describe(self, args: dict) -> tuple[str, bool]:
        """Return full metadata and sample rows for one table alias without loading DuckDB."""
        try:
            alias = DescribeTable.model_validate(args).alias
        except ValidationError as error:
            return f"Error: invalid arguments: {error.errors()[0]['msg']}", True
        if alias not in self.offered:
            return f"Error: no table has the alias {alias}.", True
        document, found = self.offered[alias]
        card = {
            k: v for k, v in found.items() if k not in {"embedding", "values", "records", "passage"}
        }
        return json.dumps({"document": document["filename"], **card}, default=str), False

    async def _workspace_ready(self) -> Workspace:
        if self._workspace is not None:
            return self._workspace
        workbooks = {
            alias: (doc, card)
            for alias, (doc, card) in self.offered.items()
            if "records" not in card
        }
        unique_docs = {str(doc["_id"]): doc for doc, _ in workbooks.values()}
        files = {doc_id: await storage.get_file(doc_id, "tables") for doc_id in unique_docs}
        sources = {
            alias: Source(files[str(doc["_id"])], card["table"])
            for alias, (doc, card) in workbooks.items()
        }
        inline = {
            alias: ([(c["name"], c["kind"]) for c in card["columns"]], card["records"])
            for alias, (_, card) in self.offered.items()
            if "records" in card
        }
        self._workspace = await asyncio.to_thread(Workspace, sources, inline)
        return self._workspace

    async def run_sql(
        self, args: dict, results: dict[str, dict], next_source: int
    ) -> tuple[str, list[dict], bool]:
        """Execute one read-only DuckDB SELECT, register its typed or computed result and reply."""
        try:
            sql = RunSql.model_validate(args).sql
            workspace = await self._workspace_ready()
            result = await asyncio.to_thread(workspace.run, sql)
        except ValidationError as error:
            return f"Error: invalid arguments: {error.errors()[0]['msg']}", [], True
        except QueryError as error:
            return f"Error: {error}", [], True
        except (ValueError, TimeoutError, duckdb.Error, BotoCoreError, ClientError) as error:
            logger.warning("Spreadsheet query failed", exc_info=True)
            return f"Error: {UNAVAILABLE} ({type(error).__name__})", [], True
        aliases = result["tables"]
        pairs = [self.offered[alias] for alias in aliases]
        sources = [_source(doc, card, sql, result) for doc, card in pairs]
        mode = "computed"
        if sources:
            found = await _typed(result, self.offered, workspace) if len(sources) == 1 else None
            if found is not None:
                mode = "stored"
            else:
                found = computed(pairs, sql, result)
            key = f"q{uuid4().hex[:12]}"
            results[key] = found
            sources[0]["result_key"] = key
            if len(sources) > 1:
                sources[0]["related_sources"] = list(range(next_source, next_source + len(sources)))
        reply = {
            "source": next_source if sources else None,
            "mode": mode,
            **{
                key: value
                for key, value in result.items()
                if key not in {"projection", "expressions"}
            },
        }
        return json.dumps(reply, ensure_ascii=False, default=str), sources, False

    async def close(self) -> None:
        """Stop any running query and close the DuckDB workspace safely through cancellation."""
        if self._workspace is not None:
            workspace = self._workspace
            self._workspace = None
            await finish(asyncio.to_thread(workspace.close))

    async def ranked_parts(
        self, alias: str, result: dict, axis: str | None, metric: str, items: list[str]
    ) -> tuple[int, dict] | None:
        selected = _ranked_item(result, axis, metric, items)
        if selected is None:
            return None
        number, item, category, value = selected
        columns = [col for col in self.offered[alias][1]["columns"] if not col.get("hidden")]
        labels = [
            col["name"]
            for col in columns
            if col.get("type") == "category" and col["name"] != category
        ]
        value_column = next(col for col in columns if col["name"] == value)
        value_type = value_column["type"]
        period = value_column.get("period")
        periods = [
            col["name"]
            for col in columns
            if period and col.get("period") not in {None, period} and col.get("type") == value_type
        ]
        table = f'"{alias}"'
        anchor = f"FROM {table} WHERE _row = {number:d}"
        fields = ", ".join(f'"{name}"' for name in [*labels, value, *periods])
        sql = (
            f"SELECT _row, row_kind, row_unit, {fields} FROM {table} WHERE NOT row_hidden "
            f'AND "{category}" = (SELECT "{category}" {anchor}) '
            f"AND row_group = (SELECT row_group {anchor}) "
            f"AND row_unit IS NOT DISTINCT FROM (SELECT row_unit {anchor}) LIMIT 13"
        )
        workspace = await self._workspace_ready()
        try:
            rows = (await asyncio.to_thread(workspace.run, sql))["rows"]
        except QueryError:
            return None
        measure = _partition(rows, number, labels, value_type, len(periods))
        if measure is None:
            return None
        row_ids = ", ".join(str(row[0]) for row in rows)
        same_rows = (
            f'SELECT _row, "{category}", "{measure}", "{value}" FROM {table} '
            f'WHERE _row IN ({row_ids}) ORDER BY "{value}" DESC, _row'
        )
        return number, {"sql": same_rows, "x": measure, "y": [value], "focus": [item]}


def _ranked_item(
    result: dict, axis: str | None, metric: str, items: list[str]
) -> tuple[int, str, str, str] | None:
    if result["mode"] != "stored" or len(result["rows"]) != 1 or result["truncated"]:
        return None
    if result["limit"] == 1:
        return None
    columns = {col["name"]: (at, col) for at, col in enumerate(result["columns"])}
    (row,) = result["rows"]
    row_at = next(at for at, col in columns.values() if col["kind"] == "row")
    number = row[row_at]
    meta = result["row_meta"].get(str(number), {})
    if not meta.get("group") or meta.get("hidden"):
        return None
    x_at, x = columns.get(axis, (None, {}))
    _, y = columns.get(metric, (None, {}))
    if not x.get("letter") or not y.get("letter") or x["hidden"] or y["hidden"]:
        return None
    item = row[x_at]
    if x["type"] == "category" and y["kind"] == "value" and item in items:
        return number, item, x["stored"], y["stored"]
    return None


def _partition(
    rows: list[list], number: int, labels: list[str], value_type: str, period_count: int
) -> str | None:
    whole = next((row for row in rows if row[0] == number), None)
    peers = [row for row in rows if row[0] != number]
    if whole is None or not 2 <= len(peers) <= 11 or any(row[1] != "data" for row in peers):
        return None
    unit = whole[2] if value_type == "mixed" else value_type
    if not unit or (whole[1] == "data" and period_count == 0):
        return None
    precision = 0 if unit == "count" else 0.0001
    for index in range(3 + len(labels), len(whole)):
        amounts = [row[index] for row in peers]
        total = whole[index]
        if not _is_numeric(total) or any(not _is_numeric(part) or part < 0 for part in amounts):
            return None
        if total <= max(amounts) or abs(math.fsum(amounts) - total) > precision:
            return None
    candidates = [
        label
        for index, label in enumerate(labels, 3)
        if len({row[index] for row in rows if row[index]}) == len(rows)
    ]
    return candidates[0] if len(candidates) == 1 else None
