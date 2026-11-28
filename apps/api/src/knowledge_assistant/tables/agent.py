"""Table discovery and read-only DuckDB query sessions over workbook and passage tables."""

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
from knowledge_assistant.tables.store import BRIEF_LABELS, phrase
from knowledge_assistant.tables.structure import VALUE_TYPES, clean_label

logger = logging.getLogger(__name__)

MAX_DOCUMENTS = 100
MAX_TABLES = 6
# The top candidate tables include row labels in their brief so the first call can name rows.
ROW_LABEL_CANDIDATES = 2
# A worksheet or title shorter than this is too short to count as named by a question.
MIN_NAME_CHARS = 2
UNAVAILABLE = "The spreadsheet tables could not be queried."

TABLE_GUIDANCE = """## Tables (DescribeTable, RunSql)
Candidate workbook tables (`a1`, `a2`, ...) and passage tables (`p1`, `p2`, ...) appear in
`available_tables` with column names, labels, types (`percent`, `count`, `amount`, `measure`,
`mixed`, `period`, `ordinal`, `category`, `text`), units, groups and sample row labels.
Every table has `_row`, `row_kind` (`'data'`, `'subtotal'`, `'total'`), `row_group`, `row_hidden`
and `row_unit` (for `mixed` tables). Call `DescribeTable` only when a table's columns or row values
are not already clear from its brief. Call `RunSql` for lookups or exploration without a visual;
for charts and tables, pass the SELECT directly to `Visualize`. Never invent numbers."""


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


def _col_brief(column: dict) -> dict:
    col_type = column.get("type") or ("measure" if column.get("kind") == "value" else "category")
    label = column.get("label") or clean_label(column.get("header", "")) or column["name"]
    item = {"name": column["name"], "label": label, "type": col_type}
    if column.get("unit"):
        item["unit"] = column["unit"]
    if column.get("period"):
        item["period"] = column["period"]
    return item


def brief(alias: str, document: dict, card: dict, *, include_labels: bool = False) -> dict:
    """Compact candidate table summary shown to the answering model."""
    summary: dict = {
        "alias": alias,
        "document": document["filename"],
        "title": card["title"],
        "worksheet": card["worksheet"],
        "description": card["description"],
        "rows": card["rows"],
        "columns": [_col_brief(column) for column in card["columns"]],
        "groups": card.get("groups", [])[:20],
    }
    if card.get("source_n"):
        summary["source"] = card["source_n"]
    if include_labels:
        labels = card.get("row_labels") or card.get("values", [])
        if labels:
            summary["row_labels"] = labels[:BRIEF_LABELS]
    return summary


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


def _carry_tables(found: list[dict], carried: list[dict]) -> dict[str, tuple[dict, dict]]:
    """Rebind tables referenced by the active visual under their saved aliases."""
    by_doc = {str(doc["_id"]): doc for doc in found}
    bound: dict[str, tuple[dict, dict]] = {}
    for entry in carried:
        alias = entry.get("alias", "")
        if not alias.startswith("a"):
            continue
        doc = by_doc.get(str(entry.get("document_id", "")))
        if doc is None:
            continue
        match = next(
            (c for c in doc.get("tables", []) if c.get("table") == entry.get("table")),
            None,
        )
        if match is not None:
            bound[alias] = (doc, match)
    return bound


async def discover(
    state: dict, carried: list[dict] | None = None
) -> tuple[list[dict], dict[str, tuple[dict, dict]], str | None]:
    """Rank up to MAX_TABLES candidate spreadsheet tables, keeping carried visual aliases."""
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
    offered = _carry_tables(found, carried or [])
    try:
        chosen = await candidates(state["analysis"].question, found)
    except (ValueError, TimeoutError, httpx.HTTPError, openai.OpenAIError) as error:
        if is_budget_error(error):
            raise
        logger.warning("Spreadsheet tables could not be ranked", exc_info=True)
        return [], {}, UNAVAILABLE
    used_pairs = {(str(doc["_id"]), card["table"]) for doc, card in offered.values()}
    next_n = 1
    for doc, card in chosen:
        if len(offered) >= MAX_TABLES:
            break
        key = (str(doc["_id"]), card["table"])
        if key in used_pairs:
            continue
        while f"a{next_n}" in offered:
            next_n += 1
        offered[f"a{next_n}"] = (doc, card)
        used_pairs.add(key)
    briefs = [
        brief(alias, doc, card, include_labels=idx < ROW_LABEL_CANDIDATES)
        for idx, (alias, (doc, card)) in enumerate(offered.items())
    ]
    return briefs, offered, None


def _source(document: dict, card: dict, sql: str, result: dict) -> dict:
    lines = [" | ".join(result["columns"])]
    lines += [
        " | ".join("" if value is None else str(value) for value in row) for row in result["rows"]
    ]
    if result["truncated"]:
        lines.append("(more rows not shown)")
    notes = " ".join(card.get("notes", [])[:5])
    return {
        "document_id": str(document["_id"]),
        "filename": document["filename"],
        "chunk_id": None,
        "page_start": card["page"],
        "page_end": card["page"],
        "worksheet": card["worksheet"],
        "table": card.get("table"),
        "cell_range": card["source_range"],
        "section": card.get("section") or card["worksheet"],
        "text": f"{card['title']} ({card['worksheet']}, {card['cell_range']}). "
        f"{card['description']}\nNotes: {notes}\nVerified SQL over the native workbook:\n{sql}\n"
        "Result:\n" + "\n".join(lines),
    }


def _kind(stored: str | None, columns: dict[str, dict]) -> str:
    if stored == "_row":
        return "row"
    if stored == "row_group":
        return "label"
    if stored == "row_unit":
        return "unit"
    if stored and stored.endswith("_shown") and stored[:-6] in columns:
        return "shown"
    return columns.get(stored or "", {}).get("kind", "other")


def _col_type(column: dict, fallback: str) -> str:
    if column.get("type"):
        return column["type"]
    return "measure" if fallback == "value" else "category"


def typed(document: dict, card: dict, result: dict, row_meta: dict[str, dict]) -> dict:
    """A direct projection's result with each column's stored type, label, header and letter."""
    columns = {column["name"]: column for column in card["columns"]}
    exprs = result.get("expressions") or []
    described = []
    for idx, (name, stored) in enumerate(
        zip(result["columns"], result["projection"]["columns"], strict=True)
    ):
        kind = _kind(stored, columns)
        column = columns.get(stored[:-6] if kind == "shown" else stored or "", {})
        expr = exprs[idx] if idx < len(exprs) else {}
        if stored is None:
            src = columns.get(expr.get("column") or "") if expr.get("kind") == "agg" else None
            if src is not None:
                column, kind = src, "value"
            else:
                vals = [r[idx] for r in result["rows"] if r[idx] is not None]
                if vals and all(_is_numeric(v) for v in vals):
                    kind = "value"
        described.append(
            {
                "name": name,
                "stored": stored,
                "kind": kind,
                "type": _col_type(column, kind),
                "label": "Group"
                if stored == "row_group"
                else column.get("label") or clean_label(column.get("header", "")) or name,
                "header": "Group" if stored == "row_group" else column.get("header", ""),
                "letter": column.get("letter") if stored is not None else None,
                "unit": column.get("unit", ""),
                "period": column.get("period"),
                "hidden": bool(column.get("hidden")),
                "sourced": True if stored is not None else bool(expr.get("sourced")),
            }
        )
    return {
        "mode": "stored",
        "filename": document["filename"],
        "worksheet": card["worksheet"],
        "page": card.get("page"),
        "source_n": card.get("source_n"),
        "table": card.get("table"),
        "title": card.get("title", ""),
        "columns": described,
        "rows": result["rows"],
        "truncated": result["truncated"],
        "limit": result["projection"]["limit"],
        "row_meta": row_meta,
    }


def _is_numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _looks_numeric_text(text: str) -> bool:
    cleaned = text.strip().replace(",", "").rstrip("%")
    try:
        float(cleaned)
    except ValueError:
        return False
    return True


def _lookup_source_col(col_name: str | None, pairs: list[tuple[dict, dict]]) -> dict | None:
    if not col_name:
        return None
    for _, card in pairs:
        for col in card.get("columns", []):
            if col["name"].lower() == col_name.lower():
                return col
    return None


def computed(
    pairs: list[tuple[dict, dict]],
    sql: str,
    result: dict,
    declared_types: dict[str, str] | None = None,
) -> dict:
    """A verified SQL aggregate or expression result with propagated or declared column types."""
    exprs = result.get("expressions") or []
    declared = declared_types or {}
    described = []
    for index, name in enumerate(result["columns"]):
        values = [row[index] for row in result["rows"] if row[index] is not None]
        is_val = bool(values) and all(_is_numeric(value) for value in values)
        expr = exprs[index] if index < len(exprs) else {"kind": "other", "column": None}
        src = _lookup_source_col(expr.get("column"), pairs)
        if expr["kind"] == "count":
            col_type, unit, label = "count", "", clean_label(name.replace("_", " "))
        elif expr["kind"] in {"column", "agg"} and src is not None:
            col_type = _col_type(src, src.get("kind", "value" if is_val else "label"))
            unit = src.get("unit", "")
            label = src.get("label") or clean_label(src.get("header", "")) or name
        elif name in declared and declared[name] in VALUE_TYPES:
            col_type, unit, label = declared[name], "", clean_label(name.replace("_", " "))
        else:
            col_type = "measure" if is_val else "category"
            unit, label = "", clean_label(name.replace("_", " "))
        kind = "value" if is_val or col_type in VALUE_TYPES else "label"
        described.append(
            {
                "name": name,
                "stored": None,
                "kind": kind,
                "type": col_type,
                "label": label,
                "header": src.get("header", name) if src else name,
                "letter": None,
                "unit": unit,
                "period": src.get("period") if src else None,
                "hidden": False,
                "sourced": bool(expr.get("sourced")),
            }
        )
    filenames = list(dict.fromkeys(doc["filename"] for doc, _ in pairs))
    worksheets = list(
        dict.fromkeys(card["worksheet"] for _, card in pairs if card.get("worksheet"))
    )
    pages = [card.get("page") for _, card in pairs if card.get("page")]
    source_ns = [card.get("source_n") for _, card in pairs if card.get("source_n")]
    return {
        "mode": "computed",
        "sql": sql,
        "filename": filenames[0] if len(filenames) == 1 else ", ".join(filenames),
        "worksheet": worksheets[0] if len(worksheets) == 1 else ", ".join(worksheets),
        "page": pages[0] if len(pages) == 1 else None,
        "source_n": source_ns[0] if len(source_ns) == 1 else None,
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
                "type": col.get("type", "measure"),
                "label": col.get("label", ""),
                "header": col.get("header", ""),
                "letter": col.get("letter"),
                "unit": col.get("unit", ""),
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
    """The typed form of a result that projects stored rows, with every returned row's metadata."""
    lineage = result["projection"]
    if lineage is None or "_row" not in lineage["columns"]:
        return None
    at = lineage["columns"].index("_row")
    rows = [row[at] for row in result["rows"] if isinstance(row[at], int)]
    meta = await asyncio.to_thread(workspace.row_kinds, lineage["table"], rows)
    found = typed(*offered[lineage["table"]], result, meta)
    return await _attach_shown(found, lineage["table"], at, rows, workspace)


def _matching_source(existing: list[dict], doc_id: str, card: dict) -> int | None:
    sheet, table_id = card.get("worksheet") or "", card.get("table") or ""
    if not (sheet or table_id):
        return None
    for idx, src in enumerate(existing, 1):
        if str(src.get("document_id")) != doc_id:
            continue
        src_table = src.get("table")
        if table_id and src_table:
            if src_table == table_id:
                return idx
        elif sheet and (src.get("worksheet") or "") == sheet and not src_table:
            return idx
    return None


def _attach_query(src: dict, query_src: dict, key: str) -> None:
    if not src.get("table") and query_src.get("table"):
        src["table"] = query_src["table"]
    if "Verified SQL" not in (src.get("text") or ""):
        src["text"] = f"{src.get('text', '').rstrip()}\n\n{query_src['text']}"
    src.setdefault("result_key", key)


class TableSession:
    """Lazy read-only DuckDB session serving workbook (`aN`) and passage (`pN`) tables."""

    def __init__(
        self,
        offered: dict[str, tuple[dict, dict]],
        passage_tables: dict[str, tuple[dict, dict, bytes]] | None = None,
    ) -> None:
        self.offered: dict[str, tuple[dict, dict]] = dict(offered)
        self._inline: dict[str, bytes] = {}
        for alias, (doc, card, data) in (passage_tables or {}).items():
            self.offered[alias] = (doc, card)
            self._inline[alias] = data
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
        remote_docs = {
            str(doc["_id"]): doc
            for alias, (doc, _) in self.offered.items()
            if alias not in self._inline
        }
        files = {doc_id: await storage.get_file(doc_id, "tables") for doc_id in remote_docs}
        sources = {
            alias: Source(
                self._inline[alias] if alias in self._inline else files[str(doc["_id"])],
                card["table"],
            )
            for alias, (doc, card) in self.offered.items()
        }
        self._workspace = await asyncio.to_thread(Workspace, sources)
        return self._workspace

    def _collect_sources(
        self,
        aliases: list[str],
        pairs: list[tuple[dict, dict]],
        sql: str,
        result: dict,
        next_source: int,
        existing: list[dict],
    ) -> tuple[list[dict], list[tuple[int, dict]], int | None]:
        if len(aliases) == 1 and aliases[0] in self._inline:
            return [], [], pairs[0][1].get("source_n")
        added: list[dict] = []
        reused: list[tuple[int, dict]] = []
        for alias, (doc, card) in zip(aliases, pairs, strict=True):
            if alias in self._inline:
                continue
            built_src = _source(doc, card, sql, result)
            match = _matching_source(existing, str(doc["_id"]), card)
            if match is not None:
                reused.append((match, built_src))
            else:
                added.append(built_src)
        source_num = next_source if added else (reused[0][0] if reused else None)
        return added, reused, source_num

    async def execute(
        self,
        sql: str,
        results: dict[str, dict],
        next_source: int,
        *,
        include_row: bool = False,
        declared_types: dict[str, str] | None = None,
        existing_sources: list[dict] | None = None,
    ) -> tuple[dict, dict, list[dict], int | None]:
        """Run one SELECT, register its typed or computed result, and reuse matching table cards."""
        workspace = await self._workspace_ready()
        result = await asyncio.to_thread(workspace.run, sql, include_row=include_row)
        aliases = result["tables"]
        pairs = [self.offered[alias] for alias in aliases]
        added_sources, reused_pairs, source_num = self._collect_sources(
            aliases, pairs, sql, result, next_source, existing_sources or []
        )
        found = await _typed(result, self.offered, workspace) if len(aliases) == 1 else None
        if found is None:
            found = computed(pairs, sql, result, declared_types)
        if aliases:
            key = f"q{uuid4().hex[:12]}"
            results[key] = found
            for idx, built_src in reused_pairs:
                if existing_sources is not None and 1 <= idx <= len(existing_sources):
                    _attach_query(existing_sources[idx - 1], built_src, key)
            if added_sources:
                added_sources[0]["result_key"] = key
                if len(added_sources) > 1:
                    added_sources[0]["related_sources"] = list(
                        range(next_source, next_source + len(added_sources))
                    )
        return result, found, added_sources, source_num

    async def constant_labels(
        self, alias: str, rows: list[int], exclude: set[str]
    ) -> list[tuple[str, str]]:
        """Label columns held constant across returned rows, returned as (col_name, value)."""
        if alias not in self.offered or not rows:
            return []
        card = self.offered[alias][1]
        wanted = [
            c["name"]
            for c in card.get("columns", [])
            if c.get("kind") == "label" and c["name"] not in exclude
        ]
        if not wanted:
            return []
        workspace = await self._workspace_ready()
        distinct = await asyncio.to_thread(workspace.row_label_values, alias, rows, wanted)
        return [(col, vals[0]) for col, vals in distinct.items() if len(vals) == 1]

    async def row_text_values(
        self, alias: str, row: int, exclude: set[str]
    ) -> list[tuple[str, str]]:
        """Non-numeric text values on one row across all non-excluded columns in table order."""
        if alias not in self.offered:
            return []
        card = self.offered[alias][1]
        wanted = [c["name"] for c in card.get("columns", []) if c["name"] not in exclude]
        if not wanted:
            return []
        workspace = await self._workspace_ready()
        distinct = await asyncio.to_thread(workspace.row_label_values, alias, [row], wanted)
        return [
            (col, vals[0])
            for col, vals in distinct.items()
            if len(vals) == 1 and not _looks_numeric_text(vals[0])
        ]

    async def inspect_table(self, alias: str, sql: str) -> dict | None:
        """Run an internal read-only lookup query over one table for check recovery hints."""
        if alias not in self.offered:
            return None
        try:
            workspace = await self._workspace_ready()
            return await asyncio.to_thread(workspace.run, sql)
        except (QueryError, duckdb.Error, ValueError):
            return None

    async def run_sql(
        self,
        args: dict,
        results: dict[str, dict],
        next_source: int,
        existing_sources: list[dict] | None = None,
    ) -> tuple[str, list[dict], bool]:
        """Execute one read-only DuckDB SELECT, register its typed or computed result and reply."""
        try:
            sql = RunSql.model_validate(args).sql
            result, found, sources, source_num = await self.execute(
                sql, results, next_source, existing_sources=existing_sources
            )
        except ValidationError as error:
            return f"Error: invalid arguments: {error.errors()[0]['msg']}", [], True
        except QueryError as error:
            return f"Error: {error}", [], True
        except (ValueError, TimeoutError, duckdb.Error, BotoCoreError, ClientError) as error:
            logger.warning("Spreadsheet query failed", exc_info=True)
            return f"Error: {UNAVAILABLE} ({type(error).__name__})", [], True
        reply = {
            "source": source_num,
            "mode": found["mode"],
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
