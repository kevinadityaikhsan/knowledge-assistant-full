"""Pure design compiler turning typed data and a declared task into a chart render spec."""

import math
import re
import statistics
from dataclasses import dataclass
from typing import Any

OTHER_LABELS = {"other", "others", "all other", "lainnya"}
FOOTNOTE_RE = re.compile(r"\s*\([0-9a-zA-Z]{1,2}\)")


def display_label(text: str) -> str:
    """Strip inline footnote markers like (1) or (5) from displayed chart labels."""
    return " ".join(FOOTNOTE_RE.sub("", text or "").split()) or (text or "")


@dataclass
class ViewInput:
    task: str
    form_hint: str | None
    x_label: str
    x_type: str
    measure_label: str
    col_type: str
    unit: str
    scope: str
    source_label: str
    items: list[dict]
    series_list: list[dict]
    series_are_periods: bool
    focus: list[str]
    reference_line: dict | None
    caveats: list[str]
    prev_colors: dict[str, int] | None = None
    view_title: str | None = None
    compact: bool = False


def unit_symbol(col_type: str, unit: str) -> str:
    if col_type == "percent":
        return "%"
    return unit.strip() if col_type in {"amount", "measure"} else ""


def format_num(value: float | None, col_type: str, unit: str, shown: str | None = None) -> str:
    """Displayed precision for a value, preserving source cell text when present."""
    if value is None:
        return "Missing"
    if shown:
        return f"{shown}%" if col_type == "percent" and "%" not in shown else shown
    if col_type == "percent":
        return f"{value:.1f}%"
    if col_type == "count" or float(value).is_integer():
        return f"{int(round(value)):,}"
    text = f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{unit} {text}".strip() if col_type == "amount" and unit else text


def format_delta(diff: float, col_type: str, unit: str) -> str:
    sign, mag = ("+" if diff > 0 else "−" if diff < 0 else ""), abs(diff)
    if col_type == "percent":
        return f"{sign}{mag:.1f} pp"
    if col_type == "count" or float(mag).is_integer():
        return f"{sign}{int(round(mag)):,}"
    num = f"{mag:,.2f}".rstrip("0").rstrip(".")
    return f"{sign}{num} {unit}".strip()


def _color_slots(names: list[str], previous: dict[str, int] | None) -> dict[str, int]:
    slots: dict[str, int] = {}
    used: set[int] = set()
    for name in names:
        slot = (previous or {}).get(name)
        if slot is not None and 0 <= slot < 5 and slot not in used:
            slots[name] = slot
            used.add(slot)
    nxt = 0
    for name in names:
        if name not in slots:
            while nxt in used and nxt < 5:
                nxt += 1
            slots[name] = nxt % 5
            used.add(slots[name])
            nxt += 1
    return slots


def _nice_axis(vals: list[float], target_ticks: int = 4) -> tuple[list[float], float] | None:
    if not vals:
        return None
    lo, hi = min(vals), max(vals)
    span = hi - lo if hi > lo else max(abs(hi) * 0.2, 1.0)
    raw = span / float(target_ticks)
    mag = 10.0 ** math.floor(math.log10(raw))
    step = next((m * mag for m in (1.0, 2.0, 2.5, 5.0, 10.0) if m * mag >= raw), 10.0 * mag)
    step = round(step, 6)
    y_min = round(math.floor((lo - step * 0.25) / step) * step, 6)
    y_max = round(math.ceil((hi + step * 0.25) / step) * step, 6)
    if lo >= 0 and y_min < 0:
        y_min = 0.0
    if y_max <= y_min:
        y_max = round(y_min + step, 6)
    return [y_min, y_max], step


def _y_range(series_list: list[dict]) -> list[float] | None:
    axis = _nice_axis([v for s in series_list for v in s["values"] if v is not None])
    return axis[0] if axis else None


def _needs_small_multiples(series_list: list[dict]) -> bool:
    active = [s for s in series_list if not s.get("reference")]
    ranges = [
        max(vs) - min(vs)
        for s in active
        if len(vs := [v for v in s["values"] if v is not None]) >= 2
    ]
    all_vals = [v for s in active for v in s["values"] if v is not None]
    if len(ranges) < 2 or not all_vals:
        return False
    med = statistics.median(ranges)
    return med > 0 and (max(all_vals) - min(all_vals)) > 4.0 * med


def choose_form(
    task: str, form_hint: str | None, n_items: int, n_series: int, periods: bool, series: list[dict]
) -> str:
    """Derive the chart form strictly from task, shape and optional explicit user hint."""
    if task == "table" or form_hint == "table":
        return "table"
    if task == "trend":
        if form_hint == "bar":
            return "grouped_bar" if n_series > 1 else "bar"
        return "small_multiples" if _needs_small_multiples(series) else "line"
    if task == "share":
        return "stacked_bar" if n_series > 1 else "bar"
    if task == "breakdown":
        return "bar"
    if form_hint == "line" and n_items >= 3:
        return "line"
    if n_series == 2 and periods and form_hint != "bar":
        return "dumbbell"
    return "grouped_bar" if n_series > 1 else "bar"


def _order(task: str, x_type: str, items: list[dict], series: list[dict]) -> list[int]:
    indices = list(range(len(items)))
    if x_type in {"period", "ordinal"} or task == "trend":
        return indices
    vals = series[-1]["values"] if series else []
    return sorted(
        indices,
        key=lambda i: (
            1 if (task == "share" and items[i]["label"].strip().lower() in OTHER_LABELS) else 0,
            1 if vals[i] is None else 0,
            -(vals[i] or 0.0),
        ),
    )


def _compare_facts(items: list, series: list, ctype: str, unit: str, focus: set[str]) -> list[str]:
    if not items or not series:
        return []
    primary = series[-1]
    pairs = [
        (items[i]["label"], primary["values"][i], primary["shown"][i])
        for i in range(len(items))
        if primary["values"][i] is not None
    ]
    facts = [f"{lbl}: {format_num(v, ctype, unit, sh)}" for lbl, v, sh in pairs[:6]]
    ranked = sorted(pairs, key=lambda p: p[1], reverse=True)
    if len(ranked) >= 2:
        (h_l, h_v, h_s), (l_l, l_v, l_s) = ranked[0], ranked[-1]
        ratio = f" ({h_v / l_v:.2f}x)" if l_v > 0 else ""
        spread = format_delta(h_v - l_v, ctype, unit)
        facts.append(
            f"Highest: {h_l} ({format_num(h_v, ctype, unit, h_s)}); lowest: {l_l} "
            f"({format_num(l_v, ctype, unit, l_s)}); spread: {spread}{ratio}"
        )
    facts += [
        f"Focus {lbl}: rank {r} of {len(ranked)}"
        for r, (lbl, _, _) in enumerate(ranked, 1)
        if lbl.lower() in focus
    ]
    return facts


def _trend_facts(periods: list[str], series: list, ctype: str, unit: str) -> list[str]:
    facts = []
    for s in series:
        pts = [
            (periods[i], s["values"][i], s["shown"][i])
            for i in range(len(periods))
            if s["values"][i] is not None
        ]
        if len(pts) < 2:
            continue
        (p0, v0, s0), (p1, v1, s1) = pts[0], pts[-1]
        hi, lo = max(pts, key=lambda p: p[1]), min(pts, key=lambda p: p[1])
        net, last = (
            format_delta(v1 - v0, ctype, unit),
            format_delta(pts[-1][1] - pts[-2][1], ctype, unit),
        )
        facts.append(
            f"{s['name']}: {p0} {format_num(v0, ctype, unit, s0)} to {p1} "
            f"{format_num(v1, ctype, unit, s1)} ({net}; peak {hi[0]} "
            f"{format_num(hi[1], ctype, unit, hi[2])}; low {lo[0]} "
            f"{format_num(lo[1], ctype, unit, lo[2])}; last step {last})"
        )
    return facts


def _share_facts(
    task: str, items: list, series: list, ctype: str, unit: str, whole: dict | None
) -> list[str]:
    if not series:
        return []
    primary = series[-1]
    total = (
        whole["value"]
        if whole and whole.get("value")
        else sum(v for v in primary["values"] if v is not None)
    )
    facts = []
    for i, item in enumerate(items):
        val = primary["values"][i]
        if val is not None:
            txt = format_num(val, ctype, unit, primary["shown"][i])
            pct = (
                f" ({val / total * 100:.1f}% of whole)"
                if total and (ctype != "percent" or task == "breakdown")
                else ""
            )
            facts.append(f"{item['label']}: {txt}{pct}")
    if whole:
        wtxt = format_num(whole["value"], ctype, unit, whole.get("shown"))
        facts.append(f"Whole ({whole['label']}): {wtxt}")
    elif task == "breakdown" and total:
        facts.append(f"Sum of shown parts: {format_num(total, ctype, unit)}")
    return facts


def _height(form: str, n_items: int, n_ser: int, has_ref: bool, compact: bool = False) -> int:
    if form == "line":
        return 175 if compact else 220
    if form == "small_multiples":
        return max(180, n_ser * (108 if compact else 124))
    if form == "stacked_bar":
        return max(110, n_ser * 32 + 40)
    if form == "grouped_bar":
        return max(124 if compact else 140, n_items * (n_ser * 15 + 16) + 36)
    row_h = 24 if compact else 28
    return max(96 if compact else 110, n_items * row_h + (40 if has_ref else 24))


def compile_view(vi: ViewInput) -> tuple[dict[str, Any], list[str], dict[str, int]]:
    """Compile checked data into a render spec, computed facts and stable color slots."""
    fset = {f.strip().lower() for f in vi.focus if f.strip()}
    form = choose_form(
        vi.task,
        vi.form_hint,
        len(vi.items),
        len(vi.series_list),
        vi.series_are_periods,
        vi.series_list,
    )
    order = _order(vi.task, vi.x_type, vi.items, vi.series_list)
    o_items = [
        {
            **vi.items[i],
            "label": display_label(vi.items[i]["label"]),
            "emphasized": vi.items[i]["label"].lower() in fset
            or display_label(vi.items[i]["label"]).lower() in fset,
        }
        for i in order
    ]
    slots = _color_slots([s["name"] for s in vi.series_list], vi.prev_colors)
    o_series = [
        dict(
            name=display_label(s["name"]),
            values=[s["values"][i] for i in order],
            shown=[format_num(s["values"][i], vi.col_type, vi.unit, s["shown"][i]) for i in order],
            cells=[s["cells"][i] for i in order],
            emphasized=s["name"].lower() in fset or display_label(s["name"]).lower() in fset,
            reference=bool(s.get("reference")),
            color_slot=slots[s["name"]],
        )
        for s in vi.series_list
    ]
    palette = (
        "emphasis"
        if fset
        else ("sequential" if form == "grouped_bar" and vi.series_are_periods else "categorical")
    )
    facts = (
        _trend_facts([it["label"] for it in o_items], o_series, vi.col_type, vi.unit)
        if vi.task == "trend"
        else _share_facts(vi.task, o_items, o_series, vi.col_type, vi.unit, vi.reference_line)
        if vi.task in {"share", "breakdown"}
        else _compare_facts(o_items, o_series, vi.col_type, vi.unit, fset)
    )
    caveats = list(vi.caveats)
    if vi.task == "breakdown" and not vi.reference_line and o_series:
        part_sum = sum(v for v in o_series[-1]["values"] if v is not None)
        if part_sum:
            caveats.insert(0, f"Sum of shown parts: {format_num(part_sum, vi.col_type, vi.unit)}")
    sym = unit_symbol(vi.col_type, vi.unit)
    head = (
        f"{vi.measure_label} ({sym})" if sym and sym not in vi.measure_label else vi.measure_label
    )
    base = (
        vi.measure_label
        if vi.task == "trend" and len(o_series) == 1
        else (f"{vi.measure_label} by {vi.x_label.lower()}" if vi.x_label else vi.measure_label)
    )
    line_axis = (
        _nice_axis([v for s in o_series for v in s["values"] if v is not None], target_ticks=4)
        if form in {"line", "small_multiples"}
        else None
    )
    series_axes = (
        [_nice_axis([v for v in s["values"] if v is not None], target_ticks=3) for s in o_series]
        if form == "small_multiples"
        else None
    )
    spec = dict(
        form=form,
        title=f"{base}, {vi.scope}" if vi.scope else base,
        caption=" · ".join(p for p in (head, vi.scope, vi.source_label, *caveats) if p),
        unit=sym,
        type=vi.col_type,
        x_label=vi.x_label,
        items=o_items,
        series=o_series,
        reference_line=vi.reference_line,
        palette_mode=palette,
        y_range=line_axis[0] if line_axis else None,
        y_interval=line_axis[1] if line_axis else None,
        series_y_axes=(
            [[ax[0][0], ax[0][1], ax[1]] if ax else None for ax in series_axes]
            if series_axes is not None
            else None
        ),
        end_labels=form == "line" and len(o_series) <= 4,
        show_legend=len(o_series) >= 2 and form != "small_multiples",
        height=_height(
            form, len(o_items), max(1, len(o_series)), bool(vi.reference_line), vi.compact
        ),
        facts=facts,
    )
    if vi.view_title:
        spec["view_title"] = vi.view_title
    return spec, facts, slots


def stat_from_trend(spec: dict) -> dict[str, Any] | None:
    """Derive a headline stat tile from a single-series trend view's latest value and step."""
    if spec.get("form") != "line" or len(spec.get("series") or []) != 1:
        return None
    s = spec["series"][0]
    items = spec.get("items") or []
    pts = [
        (items[i]["label"], s["values"][i], s["shown"][i], s["cells"][i])
        for i in range(min(len(items), len(s["values"])))
        if s["values"][i] is not None
    ]
    if not pts:
        return None
    p_last, v_last, sh_last, c_last = pts[-1]
    change, prev_p = None, None
    if len(pts) >= 2:
        prev_p = pts[-2][0]
        change = format_delta(
            v_last - pts[-2][1], spec.get("type", "measure"), spec.get("unit", "")
        )
    base_lbl = (
        spec.get("view_title") or spec.get("title", s["name"]).split(" by ")[0].split(", ")[0]
    )
    label = f"{base_lbl} ({p_last})"
    stat_spec, _ = compile_stat(
        label,
        float(v_last),
        sh_last,
        spec.get("type", "measure"),
        spec.get("unit", ""),
        c_last,
        "",
        change=change,
        change_period=prev_p,
    )
    return stat_spec


def compile_table(
    measure_label: str,
    source_label: str,
    columns: list[dict],
    rows: list[dict],
    caveats: list[str],
    view_title: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Compile a table render spec and concise grounding facts."""
    facts = [f"{len(rows)} rows"] + [
        ", ".join(f"{c['label']}: {v}" for c, v in zip(columns, r["text"], strict=True) if v)
        for r in rows[:6]
    ]
    spec: dict[str, Any] = dict(
        form="table",
        title=measure_label,
        caption=" · ".join(p for p in (measure_label, source_label, *caveats) if p),
        columns=columns,
        rows=rows,
        facts=[f for f in facts if f],
    )
    if view_title:
        spec["view_title"] = view_title
    return spec, spec["facts"]


def compile_stat(
    label: str,
    value: float,
    shown: str | None,
    col_type: str,
    unit: str,
    cell: str | None,
    source_label: str,
    change: str | None = None,
    change_period: str | None = None,
    view_title: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Compile a single-value stat tile for an overview."""
    disp = format_num(value, col_type, unit, shown)
    tail = f" ({change} vs {change_period})" if change and change_period else ""
    facts = [f"{label}: {disp}{tail}"]
    spec: dict[str, Any] = dict(
        form="stat",
        title=view_title or label,
        caption=" · ".join(p for p in (label, source_label) if p),
        stat=dict(
            label=label,
            value=value,
            shown=disp,
            cell=cell,
            change=change,
            change_period=change_period,
        ),
        facts=facts,
    )
    if view_title:
        spec["view_title"] = view_title
    return spec, facts
