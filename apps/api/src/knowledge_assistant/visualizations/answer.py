"""The Visualize and CompareClauses tools: SQL binding, semantic checks, design and visual state."""

import difflib
import json
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from knowledge_assistant.tables.agent import TableSession
from knowledge_assistant.tables.sandbox import QueryError
from knowledge_assistant.tables.structure import clean_label, extract_period
from knowledge_assistant.visualizations import design, matrix
from knowledge_assistant.visualizations.models import MAX_VISUAL_BYTES, VISUAL_TYPE, FigureRefused

VISUALIZE_TOOL_NAME = "Visualize"
COMPARE_TOOL_NAME = "CompareClauses"
MAX_CHART_ITEMS, KEEP_TOP_ITEMS, MAX_TABLE_ROWS = 12, 10, 50
NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?\b")

Task = Literal["compare", "trend", "share", "breakdown", "table"]
FormHint = Literal["bar", "line", "table"]
DeclaredType = Literal["percent", "count", "amount", "measure"]
IncludeFlag = Literal["totals", "hidden", "all"]

VISUALIZE_GUIDANCE = """## Visual answers (Visualize)
Draw with `Visualize` when `visualization_requested` is true, when the user asks for a chart,
graph, table, visual or overview, or when the answer compares 3+ values or follows 3+ periods.
Do not draw for a single value, definition, rule or yes-or-no answer (write prose with the number
in bold). With `visualization_requested` true and nothing to chart, explain why in prose.
Tasks: `compare` (values across items), `trend` (values across periods), `share` (parts of a
whole), `breakdown` (parts of one item), `table` (rows to read). For an overview, pass `views`
(2 or 3 calls; a 1-row, 1-value view becomes a stat tile). Pass `include: "totals"` or `"hidden"`
when the question is about totals or hidden rows.
Write one read-only SQL SELECT in `Visualize` over `available_tables` (`a1`, `p1`, ...). Select
stored columns directly without `ROUND`, `CASE` or unpivoting (for wide period tables, pass `x`
and all period columns in `y`) so units, precision and cell addresses stay intact. On a follow-up
with `current_visual`, edit its query or fields (when narrowing to one item, break it down into its
component rows). If a check refuses, correct the call once from its options. If two readings lead
to different answers, ask one short clarifying question naming both and draw nothing.
After `Visualize` succeeds, lead with the answer in 1 or 2 sentences from its returned `facts`,
add one caveat sentence only if needed, never describe the chart, and repeat no labeled value
beyond the key one."""

COMPARE_GUIDANCE = """## Clause matrix (CompareClauses)
Use `CompareClauses` to compare policy duties or rules from passages with verbatim quotes and
their section or table headings. Quote every duty or expectation the passages state for each
group and topic (dense matrices open in scannable mode with full clauses expandable on demand).
Keep prose to 1 or 2 sentences summarizing the key difference without restating duties."""


class ViewCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=240)
    task: Task
    sql: str = Field(min_length=1, max_length=4000)
    x: str = Field(min_length=1, max_length=80)
    y: list[str] = Field(min_length=1, max_length=10)
    series: str | None = Field(default=None, max_length=80)
    focus: list[str] | None = Field(default=None, max_length=5)
    form: FormHint | None = None
    include: IncludeFlag | None = None
    types: dict[str, DeclaredType] | None = None
    title: str | None = Field(default=None, max_length=120)


class VisualizeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str | None = Field(default=None, max_length=240)
    task: Task | None = None
    sql: str | None = Field(default=None, max_length=4000)
    x: str | None = Field(default=None, max_length=80)
    y: list[str] | None = Field(default=None, max_length=10)
    series: str | None = Field(default=None, max_length=80)
    focus: list[str] | None = Field(default=None, max_length=5)
    form: FormHint | None = None
    include: IncludeFlag | None = None
    types: dict[str, DeclaredType] | None = None
    views: list[ViewCall] | None = Field(default=None, min_length=2, max_length=3)


class CompareClausesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=160)
    rows: list[str] = Field(min_length=1, max_length=matrix.MAX_ROWS)
    columns: list[str] = Field(min_length=1, max_length=matrix.MAX_COLUMNS)
    clauses: list[matrix.Clause] = Field(min_length=1, max_length=32)


def _compact_schema(node: object) -> object:
    if isinstance(node, dict):
        return {k: _compact_schema(v) for k, v in node.items() if k != "title"}
    if isinstance(node, list):
        return [_compact_schema(v) for v in node]
    return node


VISUALIZE_TOOL = {
    "name": VISUALIZE_TOOL_NAME,
    "description": "Run a read-only SQL query and draw a grounded chart, table or overview.",
    "parameters": _compact_schema(VisualizeArgs.model_json_schema()),
}
COMPARE_TOOL = {
    "name": COMPARE_TOOL_NAME,
    "description": "Build a verified side-by-side policy clause matrix from verbatim quotes.",
    "parameters": CompareClausesArgs.model_json_schema(),
}


def _shown_idx(found: dict, name: str, meta: dict) -> int | None:
    tgt = f"{meta.get('stored') or name}_shown"
    cols = found["columns"]
    return next(
        (
            i
            for i, c in enumerate(cols)
            if c["kind"] == "shown" and tgt in {c["name"], c.get("stored")}
        ),
        None,
    )


def _cell(letter: str | None, rnum: object) -> str | None:
    return f"{letter}{rnum}" if letter and isinstance(rnum, int) else None


def _split_rows(
    found: dict, x_idx: int, include: str | None, focus: list[str]
) -> tuple[list, list]:
    row_at = next((i for i, c in enumerate(found["columns"]) if c["kind"] == "row"), None)
    meta = found.get("row_meta") or {}
    keep_h = include in {"hidden", "all"}
    keep_t = include in {"totals", "all"}
    fset = {f.strip().lower() for f in focus if f.strip()}
    peers, refs = [], []
    for row in found["rows"]:
        info = meta.get(str(row[row_at]), {}) if row_at is not None else {}
        if info.get("hidden") and not keep_h:
            continue
        rkind = info.get("kind", "data")
        lbl = "" if row[x_idx] is None else str(row[x_idx]).strip().lower()
        focused_total = lbl in fset or design.display_label(lbl).lower() in fset
        entry = (row, rkind, info.get("unit"))
        (
            refs if rkind in {"total", "subtotal"} and not (keep_t or focused_total) else peers
        ).append(entry)
    return (peers, refs) if peers else (refs, [])


def _check_count_scale(y_cols: list[dict], rows: list, y_indices: list[int]) -> None:
    if not any(c.get("type") == "mixed" for c in y_cols) or len(rows) < 2:
        return
    pos = [
        float(r[yi])
        for r, _, _ in rows
        for yi in y_indices
        if isinstance(r[yi], (int, float)) and r[yi] > 0
    ]
    if len(pos) >= 2 and max(pos) / min(pos) > 50:
        raise FigureRefused(
            "Count rows span incomparable measures on one scale. "
            "Use task 'table' or separate stat tiles in an overview."
        )


def _check_types(
    y_cols: list[dict], rows: list, y_indices: list[int], allow_mixed: bool = False
) -> tuple[str, str]:
    types, units = set(), set()
    for col in y_cols:
        ctype = col.get("type", "measure")
        if ctype == "mixed":
            if not allow_mixed and any(u is None for _, _, u in rows):
                raise FigureRefused(
                    "Result includes rows with no verified unit. "
                    "Use a table or filter to typed rows."
                )
            runits = sorted({u for _, _, u in rows if u})
            if len(runits) > 1:
                if allow_mixed:
                    return "mixed", ""
                raise FigureRefused(
                    f"Column '{col['name']}' mixes units ({', '.join(runits)}). "
                    "Filter to one row_unit or draw two views."
                )
            only = runits[0] if runits else "measure"
            types.add(only if only in {"percent", "count"} else "measure")
            if only not in {"percent", "count"}:
                units.add(only)
        else:
            types.add(ctype)
            if col.get("unit"):
                units.add(col["unit"])
    if not allow_mixed and (len(types) > 1 or len(units) > 1):
        mixed = ", ".join(sorted(types | units))
        raise FigureRefused(
            f"Value columns mix types or units ({mixed}). Draw one unit or two views."
        )
    resolved = next(iter(types), "measure")
    if not allow_mixed and resolved == "count":
        _check_count_scale(y_cols, rows, y_indices)
    return resolved, next(iter(units), "")


async def _one_item_hint(
    view: ViewCall, alias: str, label: str, y_cols: list[dict], session: TableSession
) -> str:
    pair = session.offered.get(alias)
    if not pair:
        return f"Only '{label}' remained for {view.task}."
    _, card = pair
    cur_type = y_cols[0].get("type", "measure") if y_cols else "measure"
    alt_vals = (
        [
            c["name"]
            for c in card.get("columns", [])
            if c.get("kind") == "value"
            and c.get("type") == cur_type
            and not c.get("period")
            and c["name"] not in view.y
        ]
        if cur_type != "mixed"
        else []
    )
    cols_txt = (
        f" Compare other {cur_type} columns on this row ({', '.join(alt_vals[:5])}) in y."
        if alt_vals
        else ""
    )
    lcols = [c["name"] for c in card.get("columns", []) if c.get("kind") == "label"]
    parts_txt = peers_txt = ""
    if len(lcols) >= 2 and view.x in lcols:
        safe = label.replace("'", "''")
        for other in reversed([c for c in lcols if c != view.x]):
            q = (
                f'SELECT DISTINCT "{other}" FROM "{alias}" '
                f'WHERE "{view.x}"=\'{safe}\' AND "{other}" IS NOT NULL '
                "AND row_kind='data' LIMIT 8"
            )
            res = await session.inspect_table(alias, q)
            if res and len(res["rows"]) >= 2:
                parts = ", ".join(str(r[0]) for r in res["rows"][:5] if r[0])
                name = card["worksheet"] or alias
                parts_txt = (
                    f" {name} holds multiple '{other}' rows for '{label}' ({parts}); "
                    f"retry Visualize with task: 'breakdown' and x: '{other}' over its "
                    "component rows (excluding any overall/total measure) to chart them."
                )
                break
    if view.x in lcols:
        q = f'SELECT DISTINCT "{view.x}" FROM "{alias}" WHERE row_kind=\'data\' LIMIT 8'
        res = await session.inspect_table(alias, q)
        if res and len(res["rows"]) >= 2:
            peers = ", ".join(str(r[0]) for r in res["rows"][:5] if r[0])
            peers_txt = f" Or keep the peer items ({peers}) with '{label}' as focus."
    return f"The filter leaves '{label}' only.{cols_txt}{parts_txt}{peers_txt}"


async def _check_trend_gaps(
    view: ViewCall, aliases: list[str], periods: list[str], session: TableSession
) -> None:
    if len(aliases) != 1 or len(periods) < 2 or aliases[0] not in session.offered:
        return
    card = session.offered[aliases[0]][1]
    if len(view.y) >= 2:
        all_p = [c["period"] for c in card.get("columns", []) if c.get("period")]
    else:
        q = f'SELECT DISTINCT "{view.x}" FROM "{aliases[0]}" WHERE row_kind=\'data\' ORDER BY _row'
        res = await session.inspect_table(aliases[0], q)
        all_p = [str(r[0]) for r in res["rows"] if r[0] is not None] if res else []
    if periods[0] in all_p and periods[-1] in all_p:
        lo, hi = sorted((all_p.index(periods[0]), all_p.index(periods[-1])))
        if missing := [p for p in all_p[lo : hi + 1] if p not in periods]:
            raise FigureRefused(
                f"Trend skips intermediate periods in the table: {', '.join(missing)}."
            )


def _check_focus_and_share(
    view: ViewCall, items: list[dict], series: list[dict], ctype: str, ref: dict | None
) -> None:
    if view.focus:
        pool = [it["label"] for it in items] + [s["name"] for s in series]
        low = {p.lower() for p in pool}
        for w in view.focus:
            if w.strip().lower() not in low:
                opts = ", ".join(difflib.get_close_matches(w, pool, n=4, cutoff=0.35) or pool[:10])
                raise FigureRefused(f"Focus '{w}' not in result. Available: {opts}.")
    if view.task == "share":
        for s in series:
            tot = sum(v for v in s["values"] if v is not None)
            if ctype == "percent" and not (96.0 <= tot <= 104.0):
                raise FigureRefused(
                    f"Share parts for '{s['name']}' sum to {tot:.1f}%, not 100%. Use compare."
                )
            if (
                ref
                and ref.get("value")
                and ctype != "percent"
                and abs(tot - ref["value"]) / max(ref["value"], 1e-9) > 0.03
            ):
                raise FigureRefused(
                    f"Share parts sum to {tot:g}, not {ref['value']:g}. Use compare."
                )


def _pivot_long(
    peers: list, refs: list, x_idx: int, s_idx: int, y_t: tuple, row_at: int | None
) -> tuple[list, list, bool]:
    yi, yc, sh = y_t
    labels = list(dict.fromkeys(str(r[x_idx]) for r, _, _ in peers + refs if r[x_idx] is not None))
    s_order, seen_s, grid = [], set(), {}
    for grp, is_ref in ((peers, False), (refs, True)):
        for r, _, _ in grp:
            sn, xl = str(r[s_idx]), str(r[x_idx])
            if sn not in seen_s:
                seen_s.add(sn)
                s_order.append((sn, is_ref))
            if (sn, xl) in grid:
                raise FigureRefused(
                    f"Duplicate label '{xl}' in '{sn}'. Add a distinguishing column or aggregate."
                )
            val = r[yi] if isinstance(r[yi], (int, float)) else None
            grid[(sn, xl)] = (
                val,
                r[sh] if sh is not None else None,
                _cell(yc.get("letter"), r[row_at] if row_at is not None else None),
            )
    items = [{"label": lbl, "row": i} for i, lbl in enumerate(labels)]
    series = [
        dict(
            name=sn,
            reference=is_ref,
            values=[grid.get((sn, lbl), (None, None, None))[0] for lbl in labels],
            shown=[grid.get((sn, lbl), (None, None, None))[1] for lbl in labels],
            cells=[grid.get((sn, lbl), (None, None, None))[2] for lbl in labels],
        )
        for sn, is_ref in s_order
    ]
    return items, series, all(extract_period(s["name"]) for s in series)


def _pivot_series(
    view: ViewCall,
    peers: list,
    refs: list,
    cmap: dict,
    y_info: list,
    row_at: int | None,
    card: dict | None,
) -> tuple[list, list, bool, dict | None]:
    x_idx = cmap[view.x][0]
    if (
        view.task == "trend"
        and len(y_info) >= 2
        and not view.series
        and all(c.get("period") for _, c, _ in y_info)
    ):
        items = [
            {"label": c.get("period") or c["label"], "row": i} for i, (_, c, _) in enumerate(y_info)
        ]
        series = [
            dict(
                name=str(r[x_idx]),
                reference=is_ref,
                values=[r[i] if isinstance(r[i], (int, float)) else None for i, _, _ in y_info],
                shown=[r[sh] if sh is not None else None for _, _, sh in y_info],
                cells=[
                    _cell(c.get("letter"), r[row_at] if row_at is not None else None)
                    for _, c, _ in y_info
                ],
            )
            for grp, is_ref in ((peers, False), (refs, True))
            for r, _, _ in grp
        ]
        return items, series, False, None
    if view.series:
        items, series, s_per = _pivot_long(
            peers, refs, x_idx, cmap[view.series][0], y_info[0], row_at
        )
        return items, series, s_per, None
    if len(peers) == 1 and len(y_info) >= 2 and view.task != "trend":
        r = peers[0][0]
        rnum = r[row_at] if row_at is not None else 1
        items = [{"label": yc["label"], "row": rnum} for _, yc, _ in y_info]
        series = [
            dict(
                name=str(r[x_idx]),
                reference=False,
                values=[r[yi] if isinstance(r[yi], (int, float)) else None for yi, _, _ in y_info],
                shown=[r[sh] if sh is not None else None for _, _, sh in y_info],
                cells=[_cell(yc.get("letter"), rnum) for _, yc, _ in y_info],
            )
        ]
        return items, series, False, None
    items, seen = [], set()
    for r, _, _ in peers:
        lbl = "" if r[x_idx] is None else str(r[x_idx])
        if lbl in seen:
            lcols = [c["name"] for c in (card or {}).get("columns", []) if c.get("kind") == "label"]
            raise FigureRefused(
                f"Duplicate label '{lbl}'. Add a column ({', '.join(lcols)}) or aggregate."
            )
        seen.add(lbl)
        items.append({"label": lbl, "row": r[row_at] if row_at is not None else len(items) + 1})
    series = [
        dict(
            name=yc.get("period") or yc["label"],
            reference=False,
            values=[r[yi] if isinstance(r[yi], (int, float)) else None for r, _, _ in peers],
            shown=[r[sh] if sh is not None else None for r, _, _ in peers],
            cells=[
                _cell(yc.get("letter"), r[row_at] if row_at is not None else None)
                for r, _, _ in peers
            ],
        )
        for yi, yc, sh in y_info
    ]
    ref = None
    if refs and len(y_info) == 1 and isinstance(refs[0][0][y_info[0][0]], (int, float)):
        rr, (yi, _, sh) = refs[0][0], y_info[0]
        ref = {
            "label": str(rr[x_idx]),
            "value": float(rr[yi]),
            "shown": rr[sh] if sh is not None else None,
        }
    return items, series, len(y_info) >= 2 and all(yc.get("period") for _, yc, _ in y_info), ref


def _cap_items(
    items: list, series: list, focus: list[str], caveats: list[str]
) -> tuple[list, list]:
    if len(items) <= MAX_CHART_ITEMS:
        return items, series
    n, fl = len(items), {f.lower() for f in focus}
    ranked = sorted(range(n), key=lambda i: -(series[-1]["values"][i] or -math.inf))
    kept = list(ranked[:KEEP_TOP_ITEMS])
    kept += [i for i in ranked[KEEP_TOP_ITEMS:] if items[i]["label"].lower() in fl][
        : MAX_CHART_ITEMS - len(kept)
    ]
    caveats.append(f"{len(kept)} of {n}")
    return [items[i] for i in kept], [
        {
            **s,
            "values": [s["values"][i] for i in kept],
            "shown": [s["shown"][i] for i in kept],
            "cells": [s["cells"][i] for i in kept],
        }
        for s in series
    ]


def _check_title_nums(title: str | None, facts: list[str], spec: dict) -> None:
    if not title:
        return
    clean_spec = {k: v for k, v in spec.items() if k not in {"title", "view_title"}}
    allowed = set(NUMBER_RE.findall(" ".join(facts) + " " + json.dumps(clean_spec)))
    if extra := [n for n in NUMBER_RE.findall(title) if n not in allowed]:
        raise FigureRefused(f"View title states '{extra[0]}', which is not in its computed facts.")


def _table_col_label(col: dict, dup: bool) -> str:
    label = col["label"]
    if not dup:
        return label
    ct = col.get("type", "")
    tag = "%" if ct == "percent" else (col.get("unit") or ("count" if ct == "count" else ""))
    return f"{label} ({tag})" if tag and f"({tag})" not in label else label


SEG_SPLIT_RE = re.compile(r"\s*(?:/|—|–|\|)\s*|\s+-\s+|:\s+")


def _common_measure(cols: list[dict]) -> str:
    if len(cols) < 2:
        return ""
    segs = [
        [
            p.strip()
            for p in SEG_SPLIT_RE.split(design.display_label(c.get("header") or c["label"]))
            if p.strip()
        ]
        for c in cols
    ]
    if all(len(s) >= 2 for s in segs):
        stail: list[str] = []
        for group in zip(*(reversed(s) for s in segs), strict=False):
            if len({g.lower() for g in group}) != 1:
                break
            stail.append(group[0])
        if stail:
            return stail[0]
    parts = [re.findall(r"[A-Za-z][A-Za-z0-9'-]*", design.display_label(c["label"])) for c in cols]
    if not all(parts):
        return ""
    tail: list[str] = []
    for group in zip(*(reversed(p) for p in parts), strict=False):
        if len({w.lower() for w in group}) != 1:
            break
        tail.append(group[0])
    if len(tail) < 2:
        return ""
    phrase = " ".join(reversed(tail))
    return phrase[0].upper() + phrase[1:]


def _period_scope(y_info: list, task: str = "", items: list[dict] | None = None) -> str:
    if task == "trend" and items:
        return f"{items[0]['label']}–{items[-1]['label']}"
    y_periods = [c.get("period") for _, c, _ in y_info if c.get("period")]
    if len(y_periods) >= 2:
        return f"{y_periods[0]}–{y_periods[-1]}"
    return y_periods[0] if y_periods else ""


async def _const_vals(
    session: TableSession, aliases: list[str], rows: list, row_at: int | None, x_col: dict
) -> list[str]:
    row_nums = [r[row_at] for r, _, _ in rows if row_at is not None and isinstance(r[row_at], int)]
    if len(aliases) != 1 or not row_nums:
        return []
    used = {x_col.get("stored") or x_col["name"]}
    pairs = await session.constant_labels(aliases[0], row_nums, used)
    return [design.display_label(v) for _, v in pairs]


def _run_table(
    view: ViewCall,
    found: dict,
    rows: list,
    cmap: dict,
    y_info: list,
    row_at: int | None,
    src_lbl: str,
    ctype: str,
    unit: str,
    const_vals: list[str],
) -> tuple[dict, list[str], list[str]]:
    caveats = [f"{MAX_TABLE_ROWS} of {len(rows)}"] if len(rows) > MAX_TABLE_ROWS else []
    sel = [(cmap[view.x][0], cmap[view.x][1], None), *y_info]
    counts: dict[str, int] = {}
    for _, c, _ in sel:
        counts[c["label"]] = counts.get(c["label"], 0) + 1
    if len(rows) == 1 and len(y_info) >= 3:
        r, _, r_unit = rows[0]
        rnum = r[row_at] if row_at is not None else 1
        xi, xc, _ = sel[0]
        subject = design.display_label("" if r[xi] is None else str(r[xi]))
        cols = [
            dict(name="measure", label="Measure", numeric=False),
            dict(
                name="value",
                label=subject or "Value",
                numeric=True,
                cell=_cell(xc.get("letter"), rnum),
            ),
        ]
        out = []
        for yi, yc, sh in y_info:
            lbl = _table_col_label(yc, counts[yc["label"]] > 1)
            val = design.format_num(
                r[yi],
                r_unit if yc.get("type") == "mixed" and r_unit else yc.get("type", ctype),
                yc.get("unit", unit),
                r[sh] if sh is not None else None,
            )
            out.append(dict(row=rnum, text=[lbl, val], cells=[None, _cell(yc.get("letter"), rnum)]))
        spec, facts = design.compile_table(
            subject or found.get("title") or y_info[0][1]["label"],
            src_lbl,
            cols,
            out,
            caveats,
            view.title,
        )
        _check_title_nums(view.title, facts, spec)
        return spec, facts, [subject]
    cols = [
        dict(
            name=c["name"],
            label=_table_col_label(c, counts[c["label"]] > 1),
            numeric=c["kind"] == "value",
        )
        for _, c, _ in sel
    ]
    out = []
    for r, _, r_unit in rows[:MAX_TABLE_ROWS]:
        rnum = r[row_at] if row_at is not None else len(out) + 1
        texts = [
            design.format_num(
                r[i],
                r_unit if c.get("type") == "mixed" and r_unit else c.get("type", ctype),
                c.get("unit", unit),
                r[sh] if sh is not None else None,
            )
            if c["kind"] == "value"
            else ("" if r[i] is None else str(r[i]))
            for i, c, sh in sel
        ]
        out.append(
            dict(row=rnum, text=texts, cells=[_cell(c.get("letter"), rnum) for _, c, _ in sel])
        )
    y0_lbl = y_info[0][1]["label"]
    y0_is_period = bool(y_info[0][1].get("period") and y0_lbl == y_info[0][1].get("period"))
    head = (
        const_vals[-1]
        if const_vals
        else (y0_lbl if len(y_info) == 1 and not y0_is_period else found.get("title") or y0_lbl)
    )
    extra = [v for v in const_vals[:-1] if v != head]
    per = _period_scope(y_info)
    title = " · ".join(p for p in (head, *extra, per) if p)
    spec, facts = design.compile_table(title, src_lbl, cols, out, caveats, view.title)
    _check_title_nums(view.title, facts, spec)
    return spec, facts, [r["text"][0] for r in out[:30]]


def _run_stat(
    view: ViewCall,
    row: list,
    x_idx: int,
    y_t: tuple,
    row_at: int | None,
    ctype: str,
    unit: str,
    src_lbl: str,
    const_label: str = "",
) -> tuple[dict, list[str], list[str]]:
    yi, yc, sh = y_t
    label = const_label or design.display_label(str(row[x_idx])) or yc["label"]
    spec, facts = design.compile_stat(
        label,
        float(row[yi]),
        row[sh] if sh is not None else None,
        ctype,
        unit,
        _cell(yc.get("letter"), row[row_at] if row_at is not None else None),
        src_lbl,
        view_title=view.title,
    )
    _check_title_nums(view.title, facts, spec)
    return spec, facts, [label]


async def _fetch_checked(
    view: ViewCall, session: TableSession, sources: list[dict], results: dict
) -> tuple[dict, dict, list[str], int | None, dict, list, list]:
    try:
        raw, found, added, src_n = await session.execute(
            view.sql,
            results,
            len(sources) + 1,
            include_row=True,
            declared_types=view.types,
            existing_sources=sources,
        )
    except QueryError as err:
        cols = {
            a: [c["name"] for c in cd.get("columns", [])] for a, (_, cd) in session.offered.items()
        }
        raise FigureRefused(f"SQL failed: {err}. Available columns: {json.dumps(cols)}") from None
    if not raw["tables"]:
        raise FigureRefused(
            "Query reads no offered table. Select values from available_tables (`a1`, `p1`, ...)."
        )
    sources.extend(added)
    cmap = {c["name"]: (i, c) for i, c in enumerate(found["columns"])}
    req = [view.x, *view.y, *([view.series] if view.series else [])]
    if miss := [f for f in req if f not in cmap]:
        raise FigureRefused(f"Field(s) {', '.join(miss)} not in result columns: {', '.join(cmap)}.")
    if bad_y := [n for n in view.y if not cmap[n][1].get("sourced")]:
        raise FigureRefused(
            f"Value column '{bad_y[0]}' uses typed literals instead of table data. "
            "Select values from an offered table."
        )
    if view.include not in {"hidden", "all"} and any(cmap[f][1].get("hidden") for f in req):
        raise FigureRefused(
            "Query selects a hidden column. Exclude hidden columns or pass include: 'hidden'."
        )
    peers, refs = _split_rows(found, cmap[view.x][0], view.include, view.focus or [])
    if not peers:
        raise FigureRefused("Query returned no rows.")
    return raw, found, raw["tables"], src_n, cmap, peers, refs


async def _build_view(
    view: ViewCall,
    session: TableSession,
    sources: list[dict],
    results: dict,
    prev_colors: dict | None,
    allow_stat: bool,
) -> tuple[dict, list[str], dict, list[int]]:
    _, found, aliases, src_n, cmap, peers, refs = await _fetch_checked(
        view, session, sources, results
    )
    row_at = next((i for i, c in enumerate(found["columns"]) if c["kind"] == "row"), None)
    y_info = [(cmap[n][0], cmap[n][1], _shown_idx(found, n, cmap[n][1])) for n in view.y]
    is_stat = (
        allow_stat
        and len(peers) == 1
        and len(y_info) == 1
        and not view.series
        and isinstance(peers[0][0][y_info[0][0]], (int, float))
    )
    ctype, unit = _check_types(
        [c for _, c, _ in y_info],
        peers + refs,
        [yi for yi, _, _ in y_info],
        allow_mixed=view.task == "table" and not is_stat,
    )
    place = found.get("worksheet") or (f"p. {found['page']}" if found.get("page") else "")
    src_lbl = f"{f'[{src_n}] ' if src_n else ''}{found.get('filename', '')}, {place}".strip(", ")
    tmeta = [
        dict(
            alias=a,
            document_id=str(session.offered[a][0]["_id"]),
            document=session.offered[a][0]["filename"],
            table=session.offered[a][1]["table"],
            worksheet=session.offered[a][1].get("worksheet", ""),
        )
        for a in aliases
        if a in session.offered
    ]
    base_st = dict(
        question=view.question,
        task=view.task,
        sql=view.sql,
        tables=tmeta,
        x=view.x,
        y=view.y,
        series=view.series,
        focus=view.focus,
    )
    cited_n = [src_n] if src_n else []
    x_idx, x_col = cmap[view.x]
    if is_stat:
        rnum = peers[0][0][row_at] if row_at is not None else None
        x_stored = x_col.get("stored") or x_col["name"]
        y_stored = {c.get("stored") or c["name"] for _, c, _ in y_info}
        card_cols = (
            [c["name"] for c in session.offered[aliases[0]][1].get("columns", [])]
            if len(aliases) == 1 and aliases[0] in session.offered
            else []
        )
        x_pos = card_cols.index(x_stored) if x_stored in card_cols else -1
        row_texts = (
            await session.row_text_values(aliases[0], rnum, {x_stored, *y_stored})
            if len(aliases) == 1 and isinstance(rnum, int)
            else []
        )
        more_specific = [
            v for name, v in row_texts if name in card_cols and card_cols.index(name) > x_pos
        ]
        const_lbl = design.display_label(more_specific[-1]) if more_specific else ""
        spec, facts, its = _run_stat(
            view, peers[0][0], x_idx, y_info[0], row_at, ctype, unit, src_lbl, const_lbl
        )
        return spec, facts, {**base_st, "form": "stat", "items": its}, cited_n
    if view.task == "table" or view.form == "table":
        cvals = await _const_vals(session, aliases, peers + refs, row_at, x_col)
        spec, facts, its = _run_table(
            view, found, peers + refs, cmap, y_info, row_at, src_lbl, ctype, unit, cvals
        )
        return spec, facts, {**base_st, "form": "table", "items": its}, cited_n
    card = (
        session.offered[aliases[0]][1]
        if len(aliases) == 1 and aliases[0] in session.offered
        else None
    )
    items, series, s_per, ref = _pivot_series(view, peers, refs, cmap, y_info, row_at, card)
    if ref:
        ref["shown"] = design.format_num(ref["value"], ctype, unit, ref.get("shown"))
    if view.task == "trend":
        await _check_trend_gaps(view, aliases, [it["label"] for it in items], session)
        if len(items) < 2:
            raise FigureRefused("A trend needs at least two periods.")
        if x_col.get("type") != "period" and not all(extract_period(it["label"]) for it in items):
            raise FigureRefused(
                "Trend x values must be periods (put periods on x, or pass period columns in y). "
                "Use compare for categories."
            )
    elif len(items) < 2:
        raise FigureRefused(
            await _one_item_hint(
                view,
                aliases[0] if aliases else "",
                items[0]["label"],
                [c for _, c, _ in y_info],
                session,
            )
        )
    _check_focus_and_share(view, items, series, ctype, ref)
    caveats: list[str] = []
    if view.task != "trend":
        items, series = _cap_items(items, series, view.focus or [], caveats)
    const_vals = await _const_vals(session, aliases, peers, row_at, x_col)
    single_row_cols = len(peers) == 1 and len(y_info) >= 2 and view.task != "trend"
    y0_lbl = y_info[0][1]["label"]
    y0_is_period = bool(y_info[0][1].get("period") and y0_lbl == y_info[0][1].get("period"))
    common_y = _common_measure([c for _, c, _ in y_info]) if single_row_cols else ""
    mlabel = (
        const_vals[-1]
        if const_vals
        else (
            y0_lbl
            if len(y_info) == 1 and not y0_is_period
            else common_y or found.get("title") or clean_label(view.y[0])
        )
    )
    period_scope = _period_scope(y_info, view.task, items)
    subject_scope = design.display_label(str(peers[0][0][x_idx])) if single_row_cols else ""
    extra_scope = [v for v in const_vals[:-1] if v != mlabel]
    scope = " · ".join(p for p in (*extra_scope, subject_scope, period_scope) if p)
    vi = design.ViewInput(
        view.task,
        view.form,
        x_col["label"],
        x_col.get("type", "category"),
        mlabel,
        ctype,
        unit,
        scope,
        src_lbl,
        items,
        series,
        s_per,
        view.focus or [],
        ref,
        caveats,
        prev_colors,
        view.title,
        compact=allow_stat,
    )
    spec, facts, colors = design.compile_view(vi)
    _check_title_nums(view.title, facts, spec)
    return (
        spec,
        facts,
        {
            **base_st,
            "form": spec["form"],
            "items": [it["label"] for it in spec["items"][:30]],
            "series_colors": colors,
        },
        cited_n,
    )


def _check_overview_stats(views_out: list[dict], states: list[dict], session: TableSession) -> None:
    seen: dict[str, int] = {}
    for idx, (spec, st) in enumerate(zip(views_out, states, strict=False)):
        if spec.get("form") != "stat":
            continue
        raw_lbl = spec.get("view_title") or (spec.get("stat") or {}).get("label") or ""
        key = raw_lbl.strip().lower()
        if key in seen:
            alt_cols: list[str] = []
            for t in st.get("tables") or []:
                pair = session.offered.get(t.get("alias", ""))
                if pair:
                    alt_cols.extend(
                        c["name"]
                        for c in pair[1].get("columns", [])
                        if c.get("kind") == "label" and c["name"] != st.get("x")
                    )
            hint = (
                f" Select a distinguishing column ({', '.join(dict.fromkeys(alt_cols[:4]))}) as x"
                " or pass distinct titles."
                if alt_cols
                else " Select a distinguishing column as x or pass distinct titles."
            )
            raise FigureRefused(f"Overview stat tiles share the same label '{raw_lbl}'.{hint}")
        seen[key] = idx


async def materialize_visual(
    args: dict,
    session: TableSession,
    sources: list[dict],
    query_results: dict[str, dict],
    current_visual: dict | None = None,
) -> tuple[str, dict]:
    """Validate and compile a Visualize call into a ready knowledge-figure content dict."""
    try:
        parsed = VisualizeArgs.model_validate(args)
    except ValidationError as error:
        raise FigureRefused(error.errors()[0]["msg"]) from None
    prev_colors = (current_visual or {}).get("series_colors")
    if parsed.views:
        views_out, facts, states, cited_n = [], [], [], []
        for sub in parsed.views:
            spec, f, st, cn = await _build_view(
                sub, session, sources, query_results, prev_colors, allow_stat=True
            )
            views_out.append(spec)
            facts.extend(f)
            states.append(st)
            cited_n.extend(cn)
        _check_overview_stats(views_out, states, session)
        if not any(v.get("form") == "stat" for v in views_out):
            derived_stats = [
                tile for v in views_out if (tile := design.stat_from_trend(v)) is not None
            ]
            if derived_stats:
                views_out = [*derived_stats, *views_out]
                facts = [*(f for t in derived_stats for f in t["facts"]), *facts]
        uniq = sorted(set(cited_n))
        docs = {str(n): sources[n - 1]["filename"] for n in uniq if 1 <= n <= len(sources)}
        by_doc: dict[str, list[int]] = {}
        for n in uniq:
            if str(n) in docs:
                by_doc.setdefault(docs[str(n)], []).append(n)
        overview_caption = " · ".join(
            f"{''.join(f'[{n}]' for n in ns)} {name}" for name, ns in by_doc.items()
        )
        content = dict(
            kind="visual",
            status="ready",
            form="overview",
            title=parsed.question or views_out[0]["title"],
            caption=overview_caption,
            views=views_out,
            facts=facts,
            sources=uniq,
            documents=docs,
            state=dict(
                task="overview", views=states, tables=[t for s in states for t in s["tables"]]
            ),
        )
    else:
        if not (parsed.question and parsed.task and parsed.sql and parsed.x and parsed.y):
            raise FigureRefused("Provide question, task, sql, x and y, or views for an overview.")
        single = ViewCall(**parsed.model_dump(exclude={"views"}))
        spec, facts, st, cn = await _build_view(
            single, session, sources, query_results, prev_colors, allow_stat=False
        )
        uniq = sorted(set(cn))
        docs = {str(n): sources[n - 1]["filename"] for n in uniq if 1 <= n <= len(sources)}
        content = dict(
            kind="visual", status="ready", **spec, sources=uniq, documents=docs, state=st
        )
    if len(json.dumps(content, ensure_ascii=False).encode()) > MAX_VISUAL_BYTES:
        raise FigureRefused("The visual exceeds the 64 KB limit. Narrow the SQL query.")
    return f"Drawn {content['form']}: {content['title']}. Facts: " + " | ".join(
        content["facts"][:12]
    ), content


def materialize_clauses(args: dict, sources: list[dict]) -> tuple[str, dict]:
    """Verify a CompareClauses call and wrap it into the unified card render spec."""
    try:
        parsed = CompareClausesArgs.model_validate(args)
    except ValidationError as error:
        raise FigureRefused(error.errors()[0]["msg"]) from None
    block, cited_n, caveats = matrix.build_matrix(
        parsed.title, parsed.rows, parsed.columns, parsed.clauses, sources
    )
    docs = {str(n): sources[n - 1]["filename"] for n in cited_n if 1 <= n <= len(sources)}
    src_line = (
        " ".join(f"[{n}]" for n in cited_n) + f" {', '.join(dict.fromkeys(docs.values()))}"
    ).strip()
    facts = [
        f"{r} / {c}: {len(block['cells'][ri][ci]['points'])} verified point(s)"
        for ri, r in enumerate(block["rows"])
        for ci, c in enumerate(block["columns"])
    ]
    content = dict(
        kind="visual",
        status="ready",
        form="matrix",
        title=block["title"],
        caption=" · ".join(p for p in (block["title"], src_line, *caveats) if p),
        matrix=block,
        facts=facts,
        sources=cited_n,
        documents=docs,
        state=dict(
            task="matrix",
            title=block["title"],
            rows=block["rows"],
            columns=block["columns"],
            sources=cited_n,
        ),
    )
    dims = f"{len(block['rows'])}x{len(block['columns'])}"
    return f"Drawn matrix: {content['title']} ({dims}, sources {cited_n}).", content


def activity(activity_id: str, content: dict) -> dict:
    return {"id": activity_id, "role": "activity", "activityType": VISUAL_TYPE, "content": content}


def cited(content: dict) -> set[int]:
    return {int(n) for n in content.get("sources", []) if isinstance(n, int)}


DECIMAL_COMMA_RE = re.compile(r"(?<!\d)(\d+),(\d{1,2})(?!\d)")


def _norm_nums(text: str) -> list[str]:
    norm = DECIMAL_COMMA_RE.sub(r"\1.\2", text or "")
    return [n.replace(",", "") for n in NUMBER_RE.findall(norm)]


def untraceable_numbers(
    prose: str, question: str, content: dict | None, sources: list[dict]
) -> list[str]:
    """Numbers in prose absent from the result, facts, question and cited passages."""
    cleaned = re.sub(r"\[\d+\]", " ", prose or "")
    pool = " ".join(
        [
            question or "",
            json.dumps(content or {}, ensure_ascii=False),
            *(s.get("text", "") for s in sources),
        ]
    )
    allowed = set(_norm_nums(pool))
    return sorted({n for n in _norm_nums(cleaned) if n not in allowed})
