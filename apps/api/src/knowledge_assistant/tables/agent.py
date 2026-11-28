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

TABLE_GUIDANCE = """## Spreadsheet tables (DescribeTable, RunSql)
Candidate workbook tables appear in `available_tables` with aliases (`a1`, `a2`, ...), worksheet
names, columns and groups. Every table has:
- `_row`: worksheet row number; `row_kind`: `'data'`, `'subtotal'` or `'total'`;
  `row_group`: group label when rows belong to sections; `row_hidden`: whether the sheet hides
  the row (and column metadata `hidden: true` marks hidden columns).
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
- Each successful `RunSql` call returns a new numbered `source` (`N`) you can cite as `[N]` in
  prose and pass as `source: N` to `BuildVisual`. Never invent spreadsheet numbers."""


class DescribeTable(BaseModel):
    """Inspect every column, group, note and sample row of one candidate table."""

    alias: str = Field(pattern=r"^a[0-9]+$")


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


def brief(alias: str, document: dict, card: dict) -> dict:
    """Compact candidate table summary shown to the answering model."""
    return {
        "alias": alias,
        "document": document["filename"],
        "title": card["title"],
        "worksheet": card["worksheet"],
        "description": card["description"],
        "rows": card["rows"],
        "columns": [
            {key: column[key] for key in ("name", "header", "kind", "unit")}
            for column in card["columns"]
        ],
        "groups": card["groups"][:20],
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
    offered = {f"a{n}": pair for n, pair in enumerate(chosen, 1)}
    briefs = [brief(alias, doc, card) for alias, (doc, card) in offered.items()]
    return briefs, offered, None


def _source(document: dict, card: dict, sql: str, result: dict) -> dict:
    lines = [" | ".join(result["columns"])]
    lines += [
        " | ".join("" if value is None else str(value) for value in row) for row in result["rows"]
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
                "hidden": bool(column.get("hidden")),
            }
        )
    return {
        "mode": "stored",
        "filename": document["filename"],
        "worksheet": card["worksheet"],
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
    for index, name in enumerate(result["columns"]):
        values = [row[index] for row in result["rows"] if row[index] is not None]
        is_val = bool(values) and all(_is_numeric(value) for value in values)
        described.append(
            {
                "name": name,
                "stored": None,
                "kind": "value" if is_val else "label",
                "header": name,
                "letter": None,
                "unit": "",
                "hidden": False,
            }
        )
    filenames = list(dict.fromkeys(doc["filename"] for doc, _ in pairs))
    worksheets = list(dict.fromkeys(card["worksheet"] for _, card in pairs))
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
        card = {k: v for k, v in found.items() if k not in {"embedding", "values"}}
        return json.dumps({"document": document["filename"], **card}, default=str), False

    async def _workspace_ready(self) -> Workspace:
        if self._workspace is not None:
            return self._workspace
        unique_docs = {str(doc["_id"]): doc for doc, _ in self.offered.values()}
        files = {doc_id: await storage.get_file(doc_id, "tables") for doc_id in unique_docs}
        sources = {
            alias: Source(files[str(doc["_id"])], card["table"])
            for alias, (doc, card) in self.offered.items()
        }
        self._workspace = await asyncio.to_thread(Workspace, sources)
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
            **{key: value for key, value in result.items() if key != "projection"},
        }
        return json.dumps(reply, ensure_ascii=False, default=str), sources, False

    async def close(self) -> None:
        """Stop any running query and close the DuckDB workspace safely through cancellation."""
        if self._workspace is not None:
            workspace = self._workspace
            self._workspace = None
            await finish(asyncio.to_thread(workspace.close))
