"""Server-verified visual engine supporting Excel cells, DuckDB SQL and document passages."""

import json
import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from knowledge_assistant.knowledge.identity import squash
from knowledge_assistant.visualizations import matrix
from knowledge_assistant.visualizations.models import (
    MAX_VISUAL_BYTES,
    VISUAL_TYPE,
    FigureRefused,
)

VISUAL_TOOL_NAME = "BuildVisual"
MAX_CATEGORIES = 100
MAX_EMBEDDED_TABLE_ROWS = 10
MAX_SERIES = 5
MAX_PERIODS = 20
MAX_TABLE_COLUMNS = 8
MAX_BLOCKS = 4
TITLE_CHARS = 140
MAX_UNIT_CHARS = 16

FOOTNOTE = re.compile(r"\s*\(\d{1,2}\)(?=\s*(?:$|[/:,]))")
DANGLING = re.compile(r"\s+(?:due to|for|of|by|from|in|on|with)$", re.I)
PERCENT_TEXT = re.compile(r"\bpercent(?:age)?\b|\(%\)", re.I)
PERCENT_UNITS = {"%", "pct", "percent", "percentage"}
MIXED_UNIT = re.compile(r"\b(?:varies|mixed|depends|multiple|n/a|none|unknown|or)\b", re.I)
PASSAGE_NUM = re.compile(r"(?<![A-Za-z0-9_])(-?\d+(?:,\d{3})*(?:\.\d+)?)(?![A-Za-z0-9_])")
PAREN_NEG = re.compile(r"\((\d+(?:,\d{3})*(?:\.\d+)?)\)")
MARKDOWN_DECOR = re.compile(r"[*_`~]")
WORD_TOKEN = re.compile(r"[A-Za-z0-9]{2,}")

LEFT_OUT = {"total": "total rows", "subtotal": "subtotal rows", "hidden": "rows the workbook hides"}
COLUMN_KINDS = {
    "label": "label",
    "value": "value",
    "shown": "displayed text",
    "row": "worksheet row",
    "other": "other",
}

VISUAL_GUIDANCE = """## Grounded visuals (BuildVisual)
Use `BuildVisual` for any data chart, sortable table, KPI overview or side-by-side clause matrix
when a visual makes the answer clearer than prose alone, or when the user asks for a chart, table
or dashboard. Compose 1 to 4 focused blocks:
- `kpi_row`: 2 to 4 headline metrics (with optional prior column/value for a computed delta).
- `bar`: horizontal or grouped bar chart (`>= 2` bars; optional `sort: "largest"`, `highlight`
  and dashed `baseline`).
- `line`: ordered trend chart (`2..20` periods, `1..5` lines; wide `category` + period `values`,
  or long `period_column` + metric `values`).
- `table`: clean sortable rows (`1..8` columns, omit `_row`; refuses 1-value scalars; capped at
  10 rows inside multi-block overviews).
- `matrix`: verbatim clause comparison across rows and columns verified under passage headings.
Data binding rules:
- For spreadsheet data, always run `RunSql` first and bind blocks by `source` + SQL column names
  (use `where`, `rows` or `limit` to slice cleanly without extra queries, and pass
  `include: ["totals"]` when rows are totals or subtotals). Never pass inline passage values for
  a spreadsheet source.
- For numeric tables or figures in PDF or Word passages, bind directly with `source` + verbatim
  passage numbers and labels (`categories`/`series`, `periods`/`lines`, `headers`/`data`, or KPI
  `value`). The server verifies every number verbatim against that passage.
- For multi-block overviews or dashboards (`2..4` blocks), combine headline KPIs with at least one
  `bar` or `line` chart (multi-block visuals without a chart are refused). Keep overviews compact
  and direct rather than dumping raw multi-row tables.
- If `BuildVisual` returns an error, fix the SQL or arguments and retry before writing final prose.
- After `BuildVisual` succeeds, write concise prose stating the takeaway and caveats without
  repeating the drawn data as a Markdown table."""


class KpiItemSpec(BaseModel):
    """One KPI bound to a RunSql column/row or a non-spreadsheet passage value."""

    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=80, description="Short metric label.")
    source: int = Field(ge=1, description="Numbered RunSql query source or document passage.")
    value_column: str | None = Field(
        default=None, max_length=200, description="Numeric column name in a RunSql query result."
    )
    row_column: str | None = Field(
        default=None, max_length=200, description="Optional label column to match the KPI row."
    )
    row_match: str | None = Field(
        default=None, max_length=200, description="Optional row label value to pick one row."
    )
    prior_column: str | None = Field(
        default=None,
        max_length=200,
        description="Optional prior-period value column on the same row for a computed delta.",
    )
    value: float | None = Field(
        default=None, description="Numeric value verbatim from a non-spreadsheet passage."
    )
    prior_value: float | None = Field(
        default=None, description="Optional prior value from the same passage for a delta."
    )
    prior_label: str | None = Field(
        default=None, max_length=40, description="Optional prior period label for a passage delta."
    )
    unit: str | None = Field(
        default=None, max_length=MAX_UNIT_CHARS, description="Optional short unit such as '%'."
    )
    context: str | None = Field(
        default=None, max_length=80, description="Optional short scope or period cue."
    )


class KpiRowBlockSpec(BaseModel):
    """A compact row of 2 to 4 verified headline metrics."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["kpi_row"] = "kpi_row"
    items: list[KpiItemSpec] = Field(min_length=2, max_length=4)


class PassageSeriesSpec(BaseModel):
    """One named numeric series verified verbatim against a non-spreadsheet passage."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    values: list[float | None] = Field(min_length=1, max_length=MAX_CATEGORIES)


class BarBlockSpec(BaseModel):
    """A bar comparison bound to a RunSql query result or a non-spreadsheet passage."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["bar"] = "bar"
    source: int = Field(ge=1, description="Numbered RunSql source or non-spreadsheet passage.")
    title: str | None = Field(default=None, max_length=TITLE_CHARS)
    category: str | None = Field(
        default=None, max_length=200, description="Label column naming each bar in a SQL result."
    )
    values: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_SERIES,
        description="Numeric value columns to compare in a SQL result.",
    )
    where: dict[str, str] | None = Field(
        default=None, description="Optional exact column=value filters on a SQL result."
    )
    rows: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CATEGORIES,
        description="Optional subset of category labels to keep.",
    )
    limit: int | None = Field(
        default=None,
        ge=1,
        le=MAX_CATEGORIES,
        description="Optional maximum number of bars to keep after sorting.",
    )
    include: list[Literal["totals", "hidden"]] = Field(default_factory=list, max_length=2)
    categories: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CATEGORIES,
        description="Category labels from a non-spreadsheet passage.",
    )
    series: list[PassageSeriesSpec] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_SERIES,
        description="Numeric series verified verbatim against a non-spreadsheet passage.",
    )
    unit: str | None = Field(default=None, max_length=MAX_UNIT_CHARS)
    sort: Literal["source", "largest"] = Field(
        default="source", description="'source' keeps order; 'largest' sorts descending."
    )
    highlight: str | None = Field(default=None, max_length=200)
    baseline: str | None = Field(
        default=None,
        max_length=200,
        description="Optional benchmark/total row label drawn as a dashed reference line.",
    )


class LineBlockSpec(BaseModel):
    """An ordered period trend bound to a RunSql result or a non-spreadsheet passage."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["line"] = "line"
    source: int = Field(ge=1, description="Numbered RunSql source or non-spreadsheet passage.")
    title: str | None = Field(default=None, max_length=TITLE_CHARS)
    category: str | None = Field(
        default=None,
        max_length=200,
        description="Wide SQL layout: label column naming each line (2..20 period value columns).",
    )
    period_column: str | None = Field(
        default=None,
        max_length=200,
        description="Long SQL layout: ordered period label column (1..5 value columns).",
    )
    values: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_PERIODS,
        description="Ordered period columns (wide) or metric columns (long) in a SQL result.",
    )
    where: dict[str, str] | None = Field(default=None)
    rows: list[str] | None = Field(default=None, min_length=1, max_length=MAX_PERIODS)
    include: list[Literal["totals", "hidden"]] = Field(default_factory=list, max_length=2)
    periods: list[str] | None = Field(
        default=None,
        min_length=2,
        max_length=MAX_PERIODS,
        description="Ordered period labels from a non-spreadsheet passage, earliest first.",
    )
    lines: list[PassageSeriesSpec] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_SERIES,
        description="1 to 5 series verified verbatim against a non-spreadsheet passage.",
    )
    unit: str | None = Field(default=None, max_length=MAX_UNIT_CHARS)
    highlight: str | None = Field(default=None, max_length=200)
    baseline: str | None = Field(default=None, max_length=200)


class TableBlockSpec(BaseModel):
    """A sortable data table bound to a RunSql result or a non-spreadsheet passage."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["table"] = "table"
    source: int = Field(ge=1, description="Numbered RunSql source or non-spreadsheet passage.")
    title: str | None = Field(default=None, max_length=TITLE_CHARS)
    columns: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_TABLE_COLUMNS,
        description="SQL label and value columns to list in order (omit _row).",
    )
    where: dict[str, str] | None = Field(default=None)
    rows: list[str] | None = Field(default=None, min_length=1, max_length=MAX_CATEGORIES)
    limit: int | None = Field(default=None, ge=1, le=MAX_CATEGORIES)
    include: list[Literal["totals", "hidden"]] = Field(default_factory=list, max_length=2)
    headers: list[str] | None = Field(
        default=None,
        min_length=2,
        max_length=MAX_TABLE_COLUMNS,
        description="Column headers for a non-spreadsheet passage table.",
    )
    data: list[list[str | float | None]] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CATEGORIES,
        description="Rows verified verbatim against a non-spreadsheet passage.",
    )
    unit: str | None = Field(default=None, max_length=MAX_UNIT_CHARS)


class MatrixBlockSpec(BaseModel):
    """A verbatim clause comparison grid verified under passage headings."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["matrix"] = "matrix"
    title: str | None = Field(default=None, max_length=TITLE_CHARS)
    rows: list[str] = Field(min_length=1, max_length=matrix.MAX_ROWS)
    columns: list[str] = Field(min_length=1, max_length=matrix.MAX_COLUMNS)
    cells: list[matrix.Clause] = Field(
        min_length=1, max_length=matrix.MAX_ROWS * matrix.MAX_COLUMNS * matrix.MAX_POINTS
    )


VisualBlockSpec = Annotated[
    KpiRowBlockSpec | BarBlockSpec | LineBlockSpec | TableBlockSpec | MatrixBlockSpec,
    Field(discriminator="kind"),
]


class NoteSpec(BaseModel):
    """One short methodological or coverage note tied to a numbered source."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=240)
    source: int = Field(ge=1)


class VisualSpec(BaseModel):
    """A composable server-verified visual of 1 to 4 orthogonal blocks."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=TITLE_CHARS, description="Concise visual title.")
    subtitle: str | None = Field(
        default=None, max_length=TITLE_CHARS, description="Optional short scope subtitle."
    )
    blocks: list[VisualBlockSpec] = Field(
        min_length=1,
        max_length=MAX_BLOCKS,
        description="1 to 4 blocks; multi-block visuals must include a bar or line chart.",
    )
    notes: list[NoteSpec] = Field(default_factory=list, max_length=3)


VISUAL_TOOL = {
    "name": VISUAL_TOOL_NAME,
    "description": (
        "Build a compact, server-verified visual of 1 to 4 blocks (kpi_row, bar, line, table, "
        "matrix) from RunSql query results or verified non-spreadsheet passages. Use for all "
        "charts, tables, KPI overviews and clause matrices."
    ),
    "parameters": VisualSpec.model_json_schema(),
}


def cited(content: dict) -> list[int]:
    """The numbered sources a materialized visual draws from."""
    return list(content.get("sources", []))


def describe_results(sources: list[dict], results: dict[str, dict]) -> str:
    """Compact summary of every RunSql query result's columns so the model can fix a call."""
    parts = []
    for number, source in enumerate(sources, 1):
        result = results.get(source.get("result_key") or "")
        if result is None:
            continue
        listed = ", ".join(
            f"{c['name']} ({COLUMN_KINDS[c['kind']]}{', hidden' if c.get('hidden') else ''})"
            for c in result["columns"]
        )
        kinds = {meta.get("kind", "data") for meta in result.get("row_meta", {}).values()}
        totals = ", has total/subtotal rows" if kinds - {"data"} else ""
        parts.append(
            f" Source {number} ({result['mode']}, {len(result['rows'])} rows{totals}): {listed}."
        )
    return "".join(parts)


def _plain(text: str) -> str:
    return FOOTNOTE.sub("", text).strip()


def _clean_shared(text: str) -> str:
    if text.endswith(":"):
        text = DANGLING.sub("", text[:-1].rstrip()).strip()
    return text.rstrip(":").strip()


def _factored(headers: list[str]) -> tuple[str | None, list[str]]:
    """The leading ' / ' levels every header shares, and each header without them."""
    levels = [[_plain(level) for level in header.split(" / ")] for header in headers]
    shared = 0
    while levels and all(len(item) > shared + 1 for item in levels):
        if len({tuple(item[: shared + 1]) for item in levels}) > 1:
            break
        shared += 1
    prefix = _clean_shared(" / ".join(levels[0][:shared])) if shared else None
    return prefix or None, [" / ".join(item[shared:]) for item in levels]


def _normalize_unit(raw: str | None) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.casefold() in PERCENT_UNITS:
        return "%"
    if len(text) > MAX_UNIT_CHARS or MIXED_UNIT.search(text):
        return None
    return text


def _infer_unit(columns: list[dict], shared: list[str], explicit: str | None = None) -> str | None:
    if chosen := _normalize_unit(explicit):
        return chosen
    declared = [_normalize_unit(col.get("unit")) for col in columns]
    present = {unit for unit in declared if unit}
    if len(present) == 1 and all(declared):
        return next(iter(present))
    if present:
        return None
    if any(PERCENT_TEXT.search(text) for text in shared):
        return "%"
    headers = [col.get("header") or "" for col in columns]
    if headers and all(PERCENT_TEXT.search(text) for text in headers):
        return "%"
    return None


def _places(shown: list[str | None]) -> int:
    found = [
        len(match.group(1))
        for text in shown
        if text
        for match in [re.search(r"\.(\d+)", text)]
        if match
    ]
    return max(found) if found else 0


def _format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _format_delta(
    delta: float, unit: str | None, places: int
) -> tuple[str, Literal["up", "down", "flat"]]:
    rounded = round(delta, places)
    if rounded == 0:
        rounded = 0.0
    direction: Literal["up", "down", "flat"] = (
        "up" if rounded > 0 else "down" if rounded < 0 else "flat"
    )
    sign = "+" if rounded > 0 else "-" if rounded < 0 else ""
    magnitude = f"{abs(rounded):,.{places}f}"
    suffix = " pp" if unit == "%" else ""
    return f"{sign}{magnitude}{suffix}", direction


def _resolve_label(name: str | None, labels: list[str]) -> str | None:
    if not name or not name.strip():
        return None
    wanted = name.strip().casefold()
    return next((label for label in labels if label.strip().casefold() == wanted), None)


def _source_ref(number: int, source: dict) -> dict:
    return {
        "n": number,
        "document": source.get("filename", ""),
        "worksheet": source.get("worksheet") or "",
        "page": source.get("page_start"),
    }


def _source_numbers(number: int, source: dict) -> list[int]:
    return list(source.get("related_sources") or [number])


def _get_source(number: int, sources: list[dict]) -> dict:
    if not 1 <= number <= len(sources):
        raise FigureRefused(f"Source {number} is not in this answer.")
    return sources[number - 1]


def _get_result(number: int, sources: list[dict], results: dict[str, dict]) -> tuple[dict, dict]:
    source = _get_source(number, sources)
    result = results.get(source.get("result_key") or "")
    if result is None:
        raise FigureRefused(f"Source {number} is not a RunSql query result.")
    return source, result


def _require_passage(number: int, sources: list[dict]) -> dict:
    source = _get_source(number, sources)
    if source.get("worksheet") or source.get("result_key"):
        raise FigureRefused(
            f"Source {number} is a spreadsheet; query it with RunSql and bind SQL columns."
        )
    if not source.get("text"):
        raise FigureRefused(f"Source {number} has no passage text to verify against.")
    return source


def _passage_tokens(text: str) -> list[tuple[str, float]]:
    cleaned = MARKDOWN_DECOR.sub("", matrix.plain(text))
    found: list[tuple[str, float]] = []
    for match in PASSAGE_NUM.finditer(cleaned):
        raw = match.group(1)
        found.append((raw, float(raw.replace(",", ""))))
    for match in PAREN_NEG.finditer(cleaned):
        raw = match.group(1)
        found.append((f"-{raw}", -float(raw.replace(",", ""))))
    return found


def _verify_passage_number(value: float, tokens: list[tuple[str, float]], source_num: int) -> str:
    if isinstance(value, bool) or not math.isfinite(value):
        raise FigureRefused(f"Source {source_num} value must be a finite number.")
    for raw, parsed in tokens:
        if abs(parsed - value) <= 1e-6:
            return raw
    raise FigureRefused(f"Value {value} was not found verbatim in source {source_num}.")


def _verify_passage_labels(labels: list[str], passage: str, source_num: int) -> None:
    flat = squash(matrix.plain(passage))
    if not flat:
        raise FigureRefused(f"Source {source_num} has no readable passage text.")
    matched = 0
    for label in labels:
        words = [w.casefold() for w in WORD_TOKEN.findall(label)]
        if not words or any(word in flat for word in words):
            matched += 1
    if labels and matched * 2 < len(labels):
        raise FigureRefused(
            f"Labels do not match source {source_num}; use the passage's own category labels."
        )


def _columns_map(result: dict) -> dict[str, dict]:
    return {col["name"]: col for col in result["columns"]}


def _stored_name(col: dict) -> str:
    return col.get("stored") or col["name"]


def _resolve_value_col(name: str, result: dict) -> str:
    """Map a displayed-text column name back to its underlying numeric value column."""
    cols = _columns_map(result)
    col = cols.get(name)
    if col and col["kind"] == "shown":
        base = _stored_name(col).removesuffix("_shown")
        match = next(
            (
                c["name"]
                for c in result["columns"]
                if c["kind"] == "value" and _stored_name(c) == base
            ),
            None,
        )
        return match or name
    return name


def _shown_index(name: str, result: dict) -> int | None:
    col = _columns_map(result)[name]
    if result["mode"] != "stored":
        return None
    wanted = f"{_stored_name(col)}_shown"
    return next(
        (
            at
            for at, item in enumerate(result["columns"])
            if item["kind"] == "shown" and _stored_name(item) == wanted
        ),
        None,
    )


def _read_value(
    record: list, val_at: int, shown_at: int | None, name: str, mode: str
) -> tuple[float | None, str | None]:
    raw = record[val_at]
    if raw is None:
        return None, None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        raise FigureRefused(f"Column {name} holds a non-numeric value.")
    val = float(raw)
    if mode == "stored":
        if shown_at is None or record[shown_at] in (None, ""):
            raise FigureRefused(f"Column {name} has no displayed text in the query result.")
        return val, str(record[shown_at])
    return val, _format_number(val)


def _empty_reason(left_out: set[str]) -> str:
    if left_out & {"total", "subtotal"}:
        return "All matching rows are total or subtotal rows; pass include=['totals'] to show them."
    if "hidden" in left_out:
        return "All matching rows are hidden in the workbook; pass include=['hidden'] to show them."
    return "No rows matched the block's filters."


def _apply_where(result: dict, where: dict[str, str] | None) -> list[list]:
    if not where:
        return list(result["rows"])
    index = {col["name"]: at for at, col in enumerate(result["columns"])}
    missing = [col for col in where if col not in index]
    if missing:
        raise FigureRefused(f"Filter column '{missing[0]}' is not in the query result.")
    kept = [
        record
        for record in result["rows"]
        if all(
            str(record[index[col]] or "").strip().casefold() == val.strip().casefold()
            for col, val in where.items()
        )
    ]
    if not kept:
        first_col = next(iter(where))
        samples = sorted(
            {str(r[index[first_col]]) for r in result["rows"] if r[index[first_col]] is not None}
        )[:8]
        raise FigureRefused(
            f"No rows matched where={where}. Values for {first_col}: {', '.join(samples)}."
        )
    return kept


def _row_filter(
    records: list[list],
    result: dict,
    label_col: str | None,
    rows_filter: list[str] | None,
    include: list[str],
    baseline: str | None,
) -> tuple[list[list], list[int], set[str]]:
    """Filter rows by totals/hidden rules and label subsets, keeping an explicit baseline."""
    index = {col["name"]: at for at, col in enumerate(result["columns"])}
    row_at = next((at for at, c in enumerate(result["columns"]) if c["kind"] == "row"), None)
    label_at = index.get(label_col) if label_col else None
    wanted = {item.strip().casefold() for item in rows_filter} if rows_filter else None
    base_key = baseline.strip().casefold() if baseline and baseline.strip() else None
    kept, row_nums, left_out, seen = [], [], set(), set()
    for pos, record in enumerate(records, 1):
        num = record[row_at] if row_at is not None else pos
        if result["mode"] == "stored":
            if not isinstance(num, int) or isinstance(num, bool) or num < 1 or num in seen:
                raise FigureRefused("Every stored row needs its own unique worksheet row.")
            seen.add(num)
        label_key = str(record[label_at] or "").strip().casefold() if label_at is not None else ""
        is_base = bool(base_key and label_key == base_key)
        if result["mode"] == "stored":
            meta = result.get("row_meta", {}).get(str(num), {})
            kind = meta.get("kind", "data")
            if kind != "data" and "totals" not in include and not is_base:
                left_out.add(kind)
                continue
            if meta.get("hidden") and "hidden" not in include:
                left_out.add("hidden")
                continue
        if wanted is not None and label_at is not None and label_key not in wanted and not is_base:
            continue
        kept.append(record)
        row_nums.append(int(num))
    if not kept:
        raise FigureRefused(_empty_reason(left_out))
    return kept, row_nums, left_out


def _shared_labels(shown: set[str], result: dict, kept: list[list]) -> list[str]:
    shared: list[str] = []
    for position, col in enumerate(result["columns"]):
        if col["kind"] != "label" or col["name"] in shown:
            continue
        values = {row[position] for row in kept}
        if len(values) != 1:
            continue
        text = _plain(str(next(iter(values)) or ""))
        if shared and shared[-1].endswith(":"):
            shared[-1] = f"{shared[-1][:-1].rstrip()} {text}".strip()
        elif text and text.casefold() not in {s.rstrip(":").strip().casefold() for s in shared}:
            shared.append(text)
    return [cleaned for text in shared if (cleaned := _clean_shared(text))]


def _caveats(result: dict, left_out: set[str], row_nums: list[int], drawn: set[str]) -> list[str]:
    caveats = []
    if result.get("truncated"):
        caveats.append(f"Shows {len(row_nums)} rows of a longer query result.")
    if result.get("limit"):
        caveats.append(f"The query keeps {result['limit']} rows.")
    if left_out:
        named = [LEFT_OUT[k] for k in LEFT_OUT if k in left_out]
        listed = ", ".join(named[:-1]) + " and " + named[-1] if len(named) > 1 else named[0]
        caveats.append(f"Leaves out {listed}.")
    if result["mode"] == "stored":
        meta = [result.get("row_meta", {}).get(str(n), {}) for n in row_nums]
        if any(item.get("kind", "data") != "data" for item in meta):
            caveats.append("Includes total or subtotal rows.")
        hidden = [c for c in result["columns"] if c["name"] in drawn and c.get("hidden")]
        if hidden or any(item.get("hidden") for item in meta):
            caveats.append("Includes rows or columns the workbook hides.")
    return caveats


def _check_query_columns(
    result: dict, label_col: str, value_cols: list[str], include: list[str]
) -> dict[str, int | None]:
    cols = _columns_map(result)
    cat = cols.get(label_col)
    if cat is None or cat["kind"] != "label":
        raise FigureRefused(f"Column '{label_col}' is not a label column in the query result.")
    if cat.get("hidden") and "hidden" not in include:
        raise FigureRefused(f"Column '{label_col}' is hidden in the workbook.")
    if len(set(value_cols)) != len(value_cols):
        raise FigureRefused("Each value column must appear only once.")
    shown_map: dict[str, int | None] = {}
    for name in value_cols:
        col = cols.get(name)
        if col is None or col["kind"] != "value":
            raise FigureRefused(f"Column '{name}' is not a numeric value column in the result.")
        if col.get("hidden") and "hidden" not in include:
            raise FigureRefused(f"Column '{name}' is hidden in the workbook.")
        shown_map[name] = _shown_index(name, result)
        if result["mode"] == "stored" and shown_map[name] is None:
            raise FigureRefused(f"Column '{name}' has no displayed text in the query result.")
    return shown_map


def _pick_kpi_row(item: KpiItemSpec, result: dict) -> tuple[list, int]:
    rows = result["rows"]
    if not rows:
        raise FigureRefused(f"Source {item.source} returned no rows.")
    row_at = next((i for i, c in enumerate(result["columns"]) if c["kind"] == "row"), None)
    if not item.row_match:
        rec = rows[0]
        return rec, int(rec[row_at]) if row_at is not None and isinstance(rec[row_at], int) else 1
    wanted = item.row_match.strip().casefold()
    label_indices = [
        i
        for i, c in enumerate(result["columns"])
        if c["kind"] == "label" and (not item.row_column or c["name"] == item.row_column)
    ]
    for pos, rec in enumerate(rows, 1):
        if any(str(rec[i] or "").strip().casefold() == wanted for i in label_indices):
            return rec, int(rec[row_at]) if row_at is not None and isinstance(
                rec[row_at], int
            ) else pos
    partial = [
        (pos, rec)
        for pos, rec in enumerate(rows, 1)
        if any(wanted in str(rec[i] or "").strip().casefold() for i in label_indices)
    ]
    if len(partial) == 1:
        pos, rec = partial[0]
        return rec, int(rec[row_at]) if row_at is not None and isinstance(rec[row_at], int) else pos
    raise FigureRefused(f"KPI row '{item.row_match}' was not found in source {item.source}.")


def _build_kpi_query(
    item: KpiItemSpec, sources: list[dict], results: dict[str, dict]
) -> tuple[dict, list[int]]:
    source, result = _get_result(item.source, sources, results)
    rec, row_num = _pick_kpi_row(item, result)
    cols = _columns_map(result)
    index = {c["name"]: i for i, c in enumerate(result["columns"])}
    val_name = _resolve_value_col(item.value_column or "", result)
    col = cols.get(val_name)
    if col is None or col["kind"] != "value":
        raise FigureRefused(f"KPI column '{item.value_column}' is not a numeric column.")
    val, shown = _read_value(
        rec, index[val_name], _shown_index(val_name, result), val_name, result["mode"]
    )
    if val is None or shown is None:
        raise FigureRefused(f"KPI '{item.label}' has a missing numeric value.")
    shared = [
        str(rec[i]) for i, c in enumerate(result["columns"]) if c["kind"] == "label" and rec[i]
    ]
    unit = _infer_unit([col], shared, item.unit)
    cell = f"{col['letter']}{row_num}" if result["mode"] == "stored" and col.get("letter") else None
    prior_label = prior_shown = prior_cell = delta_text = direction = None
    if item.prior_column:
        p_name = _resolve_value_col(item.prior_column, result)
        p_col = cols.get(p_name)
        if p_col is None or p_col["kind"] != "value":
            raise FigureRefused(f"KPI prior column '{item.prior_column}' is not numeric.")
        p_val, p_shown = _read_value(
            rec, index[p_name], _shown_index(p_name, result), p_name, result["mode"]
        )
        if p_val is not None and p_shown is not None:
            prior_shown = p_shown
            prior_label = _plain((p_col.get("header") or p_name).split(" / ")[-1])
            prior_cell = (
                f"{p_col['letter']}{row_num}"
                if result["mode"] == "stored" and p_col.get("letter")
                else None
            )
            delta_text, direction = _format_delta(val - p_val, unit, _places([shown, p_shown]))
    return {
        "label": item.label.strip(),
        "value": val,
        "shown": shown,
        "unit": unit,
        "cell": cell,
        "provenance": "cells" if result["mode"] == "stored" else "sql",
        "source": _source_ref(item.source, source),
        "prior_label": prior_label,
        "prior_shown": prior_shown,
        "prior_cell": prior_cell,
        "delta_text": delta_text,
        "direction": direction,
        "context": item.context.strip() if item.context else None,
    }, _source_numbers(item.source, source)


def _build_kpi_passage(item: KpiItemSpec, sources: list[dict]) -> tuple[dict, list[int]]:
    source = _require_passage(item.source, sources)
    if item.value is None:
        raise FigureRefused(f"KPI '{item.label}' needs either value_column or a passage value.")
    tokens = _passage_tokens(source["text"])
    shown = _verify_passage_number(item.value, tokens, item.source)
    unit = _normalize_unit(item.unit)
    prior_shown = delta_text = direction = None
    if item.prior_value is not None:
        prior_shown = _verify_passage_number(item.prior_value, tokens, item.source)
        delta_text, direction = _format_delta(
            item.value - item.prior_value, unit, _places([shown, prior_shown])
        )
    return {
        "label": item.label.strip(),
        "value": float(item.value),
        "shown": shown,
        "unit": unit,
        "cell": None,
        "provenance": "passage",
        "source": _source_ref(item.source, source),
        "prior_label": item.prior_label.strip() if item.prior_label else None,
        "prior_shown": prior_shown,
        "prior_cell": None,
        "delta_text": delta_text,
        "direction": direction,
        "context": item.context.strip() if item.context else None,
    }, [item.source]


def _build_kpi_row(
    spec: KpiRowBlockSpec, sources: list[dict], results: dict[str, dict]
) -> tuple[dict, list[int], list[str]]:
    items, used = [], set()
    for item in spec.items:
        if item.value_column:
            built, nums = _build_kpi_query(item, sources, results)
        else:
            built, nums = _build_kpi_passage(item, sources)
        items.append(built)
        used.update(nums)
    return {"kind": "kpi_row", "items": items}, sorted(used), []


def _sort_and_limit_bars(
    categories: list[dict],
    series: list[dict],
    sort: Literal["source", "largest"],
    limit: int | None,
    baseline: str | None,
) -> tuple[list[dict], list[dict]]:
    order = list(range(len(categories)))
    if sort == "largest" and series:
        primary = series[0]["values"]
        order.sort(key=lambda i: (primary[i] is None, -(primary[i] or 0.0)))
    if limit is not None and len(order) > limit:
        peers = [i for i in order if categories[i]["label"] != baseline][:limit]
        base = [i for i in order if categories[i]["label"] == baseline]
        order = [*peers, *base]
    new_cats = [categories[i] for i in order]
    new_series = [
        {
            "name": s["name"],
            "values": [s["values"][i] for i in order],
            "shown": [s["shown"][i] for i in order],
            "cells": [s["cells"][i] for i in order],
        }
        for s in series
    ]
    return new_cats, new_series


def _validate_bar_count(categories: list[dict], series: list[dict], baseline: str | None) -> None:
    peers = sum(1 for c in categories if c["label"] != baseline)
    if peers == 0 or (peers == 1 and len(series) == 1):
        raise FigureRefused("A bar chart needs at least two bars.")


def _build_bar_query(
    spec: BarBlockSpec, sources: list[dict], results: dict[str, dict]
) -> tuple[dict, list[int], list[str]]:
    source, result = _get_result(spec.source, sources, results)
    if not spec.category or not spec.values:
        raise FigureRefused("A SQL bar block needs category and values column names.")
    value_cols = [_resolve_value_col(name, result) for name in spec.values]
    shown_map = _check_query_columns(result, spec.category, value_cols, spec.include)
    filtered = _apply_where(result, spec.where)
    kept, row_nums, left_out = _row_filter(
        filtered, result, spec.category, spec.rows, spec.include, spec.baseline
    )
    cols = _columns_map(result)
    index = {c["name"]: i for i, c in enumerate(result["columns"])}
    categories = []
    series = [
        {"name": cols[n].get("header") or n, "values": [], "shown": [], "cells": []}
        for n in value_cols
    ]
    for record, num in zip(kept, row_nums, strict=True):
        label = record[index[spec.category]]
        if label in (None, ""):
            raise FigureRefused("Every bar row needs a non-empty category label.")
        categories.append({"label": str(label), "row": num})
        for name, item in zip(value_cols, series, strict=True):
            val, text = _read_value(record, index[name], shown_map[name], name, result["mode"])
            cell = (
                f"{cols[name]['letter']}{num}"
                if result["mode"] == "stored" and val is not None and cols[name].get("letter")
                else None
            )
            item["values"].append(val)
            item["shown"].append(text)
            item["cells"].append(cell)
    labels = [c["label"] for c in categories]
    baseline = _resolve_label(spec.baseline, labels)
    highlight = _resolve_label(spec.highlight, labels)
    categories, series = _sort_and_limit_bars(categories, series, spec.sort, spec.limit, baseline)
    _validate_bar_count(categories, series, baseline)
    subtitle, names = _factored([item["name"] for item in series])
    for item, name in zip(series, names, strict=True):
        item["name"] = name
    shared = _shared_labels({spec.category}, result, kept)
    unit = _infer_unit([cols[n] for n in value_cols], shared, spec.unit)
    cat_header = _plain(cols[spec.category].get("header") or "") or "Category"
    auto_title = ", ".join([*shared, *(s["name"] for s in series)])
    title = (spec.title or (f"{auto_title} by {cat_header}" if auto_title else cat_header)).strip()
    caveats = _caveats(
        result, left_out, [c["row"] for c in categories], {spec.category, *value_cols}
    )
    block = {
        "kind": "bar",
        "title": title[:TITLE_CHARS],
        "subtitle": subtitle,
        "unit": unit,
        "category": cat_header,
        "provenance": "cells" if result["mode"] == "stored" else "sql",
        "source": _source_ref(spec.source, source),
        "categories": categories,
        "series": series,
        "sort": spec.sort,
        "highlight": highlight,
        "baseline": baseline,
        "caveats": caveats,
    }
    return block, _source_numbers(spec.source, source), caveats


def _build_bar_passage(
    spec: BarBlockSpec, sources: list[dict]
) -> tuple[dict, list[int], list[str]]:
    source = _require_passage(spec.source, sources)
    if not spec.categories or not spec.series:
        raise FigureRefused("A passage bar block needs categories and series.")
    tokens = _passage_tokens(source["text"])
    _verify_passage_labels(spec.categories, source["text"], spec.source)
    categories = [{"label": label.strip(), "row": i} for i, label in enumerate(spec.categories, 1)]
    series = []
    for item in spec.series:
        if len(item.values) != len(categories):
            raise FigureRefused(f"Series '{item.name}' length must match categories.")
        vals, texts = [], []
        for val in item.values:
            if val is None:
                vals.append(None)
                texts.append(None)
            else:
                texts.append(_verify_passage_number(val, tokens, spec.source))
                vals.append(float(val))
        series.append(
            {"name": item.name.strip(), "values": vals, "shown": texts, "cells": [None] * len(vals)}
        )
    labels = [c["label"] for c in categories]
    baseline = _resolve_label(spec.baseline, labels)
    highlight = _resolve_label(spec.highlight, labels)
    categories, series = _sort_and_limit_bars(categories, series, spec.sort, spec.limit, baseline)
    _validate_bar_count(categories, series, baseline)
    title = (spec.title or ", ".join(s["name"] for s in series)).strip()[:TITLE_CHARS]
    block = {
        "kind": "bar",
        "title": title,
        "subtitle": None,
        "unit": _normalize_unit(spec.unit),
        "category": "Category",
        "provenance": "passage",
        "source": _source_ref(spec.source, source),
        "categories": categories,
        "series": series,
        "sort": spec.sort,
        "highlight": highlight,
        "baseline": baseline,
        "caveats": [],
    }
    return block, [spec.source], []


def _attach_line_deltas(lines: list[dict], unit: str | None) -> None:
    places = _places([t for line in lines for t in line["shown"]])
    for line in lines:
        pts = [v for v in line["values"] if v is not None]
        if len(pts) >= 2:
            delta_text, direction = _format_delta(pts[-1] - pts[0], unit, places)
            line["delta_text"] = delta_text
            line["direction"] = direction
        else:
            line["delta_text"] = None
            line["direction"] = None


def _build_line_wide(
    spec: LineBlockSpec, source: dict, result: dict
) -> tuple[dict, list[int], list[str]]:
    if not spec.category or not spec.values or len(spec.values) < 2:
        raise FigureRefused("A wide SQL line block needs category and at least two period columns.")
    value_cols = [_resolve_value_col(name, result) for name in spec.values]
    shown_map = _check_query_columns(result, spec.category, value_cols, spec.include)
    filtered = _apply_where(result, spec.where)
    kept, row_nums, left_out = _row_filter(
        filtered, result, spec.category, spec.rows, spec.include, spec.baseline
    )
    if len(kept) > MAX_SERIES:
        raise FigureRefused(f"A line chart draws at most {MAX_SERIES} lines; filter rows first.")
    cols = _columns_map(result)
    index = {c["name"]: i for i, c in enumerate(result["columns"])}
    subtitle, periods = _factored([cols[n].get("header") or n for n in value_cols])
    lines = []
    for record, num in zip(kept, row_nums, strict=True):
        label = record[index[spec.category]]
        if label in (None, ""):
            raise FigureRefused("Every line row needs a non-empty label.")
        vals, texts, cells = [], [], []
        for name in value_cols:
            val, text = _read_value(record, index[name], shown_map[name], name, result["mode"])
            cell = (
                f"{cols[name]['letter']}{num}"
                if result["mode"] == "stored" and val is not None and cols[name].get("letter")
                else None
            )
            vals.append(val)
            texts.append(text)
            cells.append(cell)
        lines.append(
            {"name": str(label), "row": num, "values": vals, "shown": texts, "cells": cells}
        )
    if not any(sum(v is not None for v in line["values"]) >= 2 for line in lines):
        raise FigureRefused("A line chart needs values in at least two periods.")
    shared = _shared_labels({spec.category}, result, kept)
    unit = _infer_unit([cols[n] for n in value_cols], shared, spec.unit)
    _attach_line_deltas(lines, unit)
    names = [line["name"] for line in lines]
    cat_header = _plain(cols[spec.category].get("header") or "") or "Series"
    auto_title = ", ".join([*shared, f"{periods[0]} to {periods[-1]}"])
    title = (spec.title or f"{auto_title} by {cat_header}").strip()[:TITLE_CHARS]
    caveats = _caveats(result, left_out, row_nums, {spec.category, *value_cols})
    block = {
        "kind": "line",
        "title": title,
        "subtitle": subtitle,
        "unit": unit,
        "category": cat_header,
        "provenance": "cells" if result["mode"] == "stored" else "sql",
        "source": _source_ref(spec.source, source),
        "periods": periods,
        "lines": lines,
        "highlight": _resolve_label(spec.highlight, names),
        "baseline": _resolve_label(spec.baseline, names),
        "caveats": caveats,
    }
    return block, _source_numbers(spec.source, source), caveats


def _build_line_long(
    spec: LineBlockSpec, source: dict, result: dict
) -> tuple[dict, list[int], list[str]]:
    if not spec.period_column or not spec.values or len(spec.values) > MAX_SERIES:
        raise FigureRefused("A long SQL line block needs period_column and 1 to 5 value columns.")
    value_cols = [_resolve_value_col(name, result) for name in spec.values]
    shown_map = _check_query_columns(result, spec.period_column, value_cols, spec.include)
    filtered = _apply_where(result, spec.where)
    kept, row_nums, left_out = _row_filter(
        filtered, result, spec.period_column, spec.rows, spec.include, None
    )
    if not 2 <= len(kept) <= MAX_PERIODS:
        raise FigureRefused(f"A line chart needs 2 to {MAX_PERIODS} periods.")
    cols = _columns_map(result)
    index = {c["name"]: i for i, c in enumerate(result["columns"])}
    periods = [str(record[index[spec.period_column]] or "") for record in kept]
    if any(not p for p in periods):
        raise FigureRefused("Every period row needs a non-empty period label.")
    subtitle, line_names = _factored([cols[n].get("header") or n for n in value_cols])
    lines = []
    for name, label in zip(value_cols, line_names, strict=True):
        vals, texts, cells = [], [], []
        for record, num in zip(kept, row_nums, strict=True):
            val, text = _read_value(record, index[name], shown_map[name], name, result["mode"])
            cell = (
                f"{cols[name]['letter']}{num}"
                if result["mode"] == "stored" and val is not None and cols[name].get("letter")
                else None
            )
            vals.append(val)
            texts.append(text)
            cells.append(cell)
        lines.append({"name": label, "row": 0, "values": vals, "shown": texts, "cells": cells})
    if not any(sum(v is not None for v in line["values"]) >= 2 for line in lines):
        raise FigureRefused("A line chart needs values in at least two periods.")
    shared = _shared_labels({spec.period_column}, result, kept)
    unit = _infer_unit([cols[n] for n in value_cols], shared, spec.unit)
    _attach_line_deltas(lines, unit)
    title = (spec.title or ", ".join([*shared, f"{periods[0]} to {periods[-1]}"])).strip()[
        :TITLE_CHARS
    ]
    caveats = _caveats(result, left_out, row_nums, {spec.period_column, *value_cols})
    block = {
        "kind": "line",
        "title": title,
        "subtitle": subtitle,
        "unit": unit,
        "category": _plain(cols[spec.period_column].get("header") or "") or "Period",
        "provenance": "cells" if result["mode"] == "stored" else "sql",
        "source": _source_ref(spec.source, source),
        "periods": periods,
        "lines": lines,
        "highlight": _resolve_label(spec.highlight, line_names),
        "baseline": _resolve_label(spec.baseline, line_names),
        "caveats": caveats,
    }
    return block, _source_numbers(spec.source, source), caveats


def _build_line_passage(
    spec: LineBlockSpec, sources: list[dict]
) -> tuple[dict, list[int], list[str]]:
    source = _require_passage(spec.source, sources)
    if not spec.periods or not spec.lines:
        raise FigureRefused("A passage line block needs periods and lines.")
    tokens = _passage_tokens(source["text"])
    _verify_passage_labels(spec.periods, source["text"], spec.source)
    lines = []
    for pos, item in enumerate(spec.lines, 1):
        if len(item.values) != len(spec.periods):
            raise FigureRefused(f"Line '{item.name}' length must match periods.")
        vals, texts = [], []
        for val in item.values:
            if val is None:
                vals.append(None)
                texts.append(None)
            else:
                texts.append(_verify_passage_number(val, tokens, spec.source))
                vals.append(float(val))
        lines.append(
            {
                "name": item.name.strip(),
                "row": pos,
                "values": vals,
                "shown": texts,
                "cells": [None] * len(vals),
            }
        )
    if not any(sum(v is not None for v in line["values"]) >= 2 for line in lines):
        raise FigureRefused("A line chart needs values in at least two periods.")
    unit = _normalize_unit(spec.unit)
    _attach_line_deltas(lines, unit)
    names = [line["name"] for line in lines]
    title = (spec.title or f"{spec.periods[0]} to {spec.periods[-1]}").strip()[:TITLE_CHARS]
    block = {
        "kind": "line",
        "title": title,
        "subtitle": None,
        "unit": unit,
        "category": "Series",
        "provenance": "passage",
        "source": _source_ref(spec.source, source),
        "periods": [p.strip() for p in spec.periods],
        "lines": lines,
        "highlight": _resolve_label(spec.highlight, names),
        "baseline": _resolve_label(spec.baseline, names),
        "caveats": [],
    }
    return block, [spec.source], []


def _prepare_table_columns(spec: TableBlockSpec, result: dict) -> tuple[list[str], list[str]]:
    if not spec.columns:
        raise FigureRefused("A SQL table block needs columns.")
    cols = _columns_map(result)
    mapped = [_resolve_value_col(n, result) for n in spec.columns]
    cleaned = [n for n in mapped if cols.get(n, {}).get("kind") != "row"] or mapped
    if len(set(cleaned)) != len(cleaned):
        raise FigureRefused("Each table column must appear only once.")
    value_cols = []
    for name in cleaned:
        col = cols.get(name)
        if col is None or col["kind"] not in {"label", "value"}:
            raise FigureRefused(f"Column '{name}' is not a label or value column in the result.")
        if col.get("hidden") and "hidden" not in spec.include:
            raise FigureRefused(f"Column '{name}' is hidden in the workbook.")
        if col["kind"] == "value":
            value_cols.append(name)
            if result["mode"] == "stored" and _shown_index(name, result) is None:
                raise FigureRefused(f"Column '{name}' has no displayed text in the query result.")
    return cleaned, value_cols


def _format_table_row(
    record: list,
    num: int,
    cleaned: list[str],
    index: dict[str, int],
    shown_map: dict[str, int | None],
    cols: dict[str, dict],
    mode: str,
) -> dict:
    text, vals, cells = [], [], []
    for name in cleaned:
        if name in shown_map:
            val, disp = _read_value(record, index[name], shown_map[name], name, mode)
            cell = (
                f"{cols[name]['letter']}{num}"
                if mode == "stored" and val is not None and cols[name].get("letter")
                else None
            )
            text.append(disp)
            vals.append(val)
            cells.append(cell)
        else:
            raw = record[index[name]]
            letter = cols[name].get("letter") if mode == "stored" else None
            text.append(None if raw in (None, "") else str(raw))
            vals.append(None)
            cells.append(f"{letter}{num}" if letter and raw not in (None, "") else None)
    return {"row": num, "text": text, "values": vals, "cells": cells}


def _build_table_query(
    spec: TableBlockSpec, sources: list[dict], results: dict[str, dict], embedded: bool
) -> tuple[dict, list[int], list[str]]:
    source, result = _get_result(spec.source, sources, results)
    cleaned, value_cols = _prepare_table_columns(spec, result)
    cols = _columns_map(result)
    primary_label = next((n for n in cleaned if cols[n]["kind"] == "label"), None)
    filtered = _apply_where(result, spec.where)
    kept, row_nums, left_out = _row_filter(
        filtered, result, primary_label, spec.rows, spec.include, None
    )
    cap = min(spec.limit or MAX_CATEGORIES, MAX_EMBEDDED_TABLE_ROWS if embedded else MAX_CATEGORIES)
    total_before_cap = len(kept)
    kept, row_nums = kept[:cap], row_nums[:cap]
    if len(kept) == 1 and len(value_cols) <= 1:
        raise FigureRefused("A single value is answered in prose.")
    index = {c["name"]: i for i, c in enumerate(result["columns"])}
    shown_map = {n: _shown_index(n, result) for n in value_cols}
    out_rows = [
        _format_table_row(record, num, cleaned, index, shown_map, cols, result["mode"])
        for record, num in zip(kept, row_nums, strict=True)
    ]
    subtitle, v_headers = _factored([cols[n].get("header") or n for n in value_cols])
    v_map = dict(zip(value_cols, v_headers, strict=True))
    shared = _shared_labels(set(cleaned), result, kept)
    unit = _infer_unit([cols[n] for n in value_cols], shared, spec.unit)
    subject = ", ".join(shared) or result.get("worksheet") or result["filename"]
    title = (spec.title or f"{subject}: {', '.join(v_headers) or 'rows'}").strip()[:TITLE_CHARS]
    caveats = _caveats(result, left_out, row_nums, set(cleaned))
    if total_before_cap > len(kept):
        caveats.append(f"Shows {len(kept)} of {total_before_cap} rows.")
    block = {
        "kind": "table",
        "title": title,
        "subtitle": subtitle,
        "unit": unit,
        "provenance": "cells" if result["mode"] == "stored" else "sql",
        "source": _source_ref(spec.source, source),
        "columns": [
            {
                "name": v_map.get(n)
                or _plain(cols[n].get("header") or "")
                or n.replace("_", " ").capitalize(),
                "kind": "value" if n in shown_map else "label",
            }
            for n in cleaned
        ],
        "rows": out_rows,
        "caveats": caveats,
    }
    return block, _source_numbers(spec.source, source), caveats


def _build_table_passage(
    spec: TableBlockSpec, sources: list[dict], embedded: bool
) -> tuple[dict, list[int], list[str]]:
    source = _require_passage(spec.source, sources)
    if not spec.headers or not spec.data:
        raise FigureRefused("A passage table block needs headers and data rows.")
    tokens = _passage_tokens(source["text"])
    cap = min(spec.limit or MAX_CATEGORIES, MAX_EMBEDDED_TABLE_ROWS if embedded else MAX_CATEGORIES)
    total = len(spec.data)
    sliced = spec.data[:cap]
    col_count = len(spec.headers)
    is_val = [False] * col_count
    out_rows = []
    for pos, row in enumerate(sliced, 1):
        if len(row) != col_count:
            raise FigureRefused("Every passage table row must match the number of headers.")
        text, vals = [], []
        for idx, cell in enumerate(row):
            if cell is None:
                text.append(None)
                vals.append(None)
            elif isinstance(cell, (int, float)) and not isinstance(cell, bool):
                text.append(_verify_passage_number(float(cell), tokens, spec.source))
                vals.append(float(cell))
                is_val[idx] = True
            else:
                text.append(str(cell))
                vals.append(None)
        out_rows.append({"row": pos, "text": text, "values": vals, "cells": [None] * col_count})
    if len(out_rows) == 1 and sum(is_val) <= 1:
        raise FigureRefused("A single value is answered in prose.")
    caveats = [f"Shows {len(out_rows)} of {total} rows."] if total > len(out_rows) else []
    block = {
        "kind": "table",
        "title": (spec.title or source.get("filename") or "Table").strip()[:TITLE_CHARS],
        "subtitle": None,
        "unit": _normalize_unit(spec.unit),
        "provenance": "passage",
        "source": _source_ref(spec.source, source),
        "columns": [
            {"name": h.strip(), "kind": "value" if is_val[i] else "label"}
            for i, h in enumerate(spec.headers)
        ],
        "rows": out_rows,
        "caveats": caveats,
    }
    return block, [spec.source], caveats


def _build_block(
    block: VisualBlockSpec,
    spec: VisualSpec,
    sources: list[dict],
    results: dict[str, dict],
    embedded: bool,
) -> tuple[dict, list[int], list[str]]:
    if isinstance(block, KpiRowBlockSpec):
        return _build_kpi_row(block, sources, results)
    if isinstance(block, BarBlockSpec):
        if block.category or block.values:
            return _build_bar_query(block, sources, results)
        return _build_bar_passage(block, sources)
    if isinstance(block, LineBlockSpec):
        if block.category or block.period_column or block.values:
            source, result = _get_result(block.source, sources, results)
            if block.period_column:
                return _build_line_long(block, source, result)
            return _build_line_wide(block, source, result)
        return _build_line_passage(block, sources)
    if isinstance(block, TableBlockSpec):
        if block.columns:
            return _build_table_query(block, sources, results, embedded)
        return _build_table_passage(block, sources, embedded)
    return matrix.build_matrix(
        block.title or spec.title, block.rows, block.columns, block.cells, sources
    )


def materialize(arguments: dict, sources: list[dict], results: dict[str, dict]) -> dict:
    """Validate and materialize a VisualSpec into a server-verified VisualContent dict."""
    try:
        spec = VisualSpec.model_validate(arguments)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise FigureRefused(f"Invalid visual specification at {where}: {first['msg']}") from None
    embedded = len(spec.blocks) >= 2
    if embedded and not any(b.kind in {"bar", "line"} for b in spec.blocks):
        raise FigureRefused(
            "A multi-block visual must include at least one bar or line chart, not only tables."
        )
    built_blocks: list[dict] = []
    used: set[int] = set()
    caveats: list[str] = []
    for block in spec.blocks:
        built, nums, block_caveats = _build_block(block, spec, sources, results, embedded)
        built_blocks.append(built)
        used.update(nums)
        for item in block_caveats:
            if item not in caveats:
                caveats.append(item)
    notes = []
    for note in spec.notes:
        if 1 <= note.source <= len(sources):
            notes.append({"text": note.text.strip(), "source": note.source})
            used.add(note.source)
    sorted_used = sorted(used)
    content = {
        "kind": "visual",
        "status": "ready",
        "title": spec.title.strip(),
        "subtitle": spec.subtitle.strip() if spec.subtitle else None,
        "blocks": built_blocks,
        "notes": notes,
        "sources": sorted_used,
        "documents": {str(n): sources[n - 1].get("filename", "") for n in sorted_used},
        "caveats": caveats,
    }
    if len(json.dumps(content, ensure_ascii=False)) > MAX_VISUAL_BYTES:
        raise FigureRefused("The visual exceeds its size limit; show fewer rows or blocks.")
    return content


def activity(activity_id: str, content: dict) -> dict:
    """Wrap materialized visual content as a host activity snapshot."""
    return {
        "id": activity_id,
        "role": "activity",
        "activityType": VISUAL_TYPE,
        "content": content,
    }
