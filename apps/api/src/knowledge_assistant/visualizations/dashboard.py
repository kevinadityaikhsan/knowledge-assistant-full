"""Server-bound composable dashboards: KPI strips, tabs and embedded bar, line and table panels."""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from knowledge_assistant.visualizations import figures
from knowledge_assistant.visualizations.insights import (
    HEADLINE_CHARS,
    format_delta,
    infer_unit,
    verify_headline,
)

DASHBOARD_TOOL_NAME = "showDashboard"
DASHBOARD_CALL_CHARS = 12_000
MAX_DASHBOARD_BYTES = 64_000
MAX_TABS = 4
MAX_KPIS = 4
MAX_PANELS_PER_TAB = 6
MAX_NOTES = 4

DASHBOARD_GUIDANCE = """## Analytical dashboard
showDashboard composes a multi-panel analytical dashboard from query-result sources: a top KPI
strip, up to four tabs, and a bento grid of server-bound bar charts, line charts and tables plus
brief cited notes. Use showDashboard rather than an HTML interface whenever the dashboard's KPIs,
charts and tables come from query-result sources, so every number is server-bound with hover
tooltips, cross-filtering, CSV export and cell provenance. Keep generateSandboxedUi for custom
diagrams, branching flows or visuals built only from narrative passages."""


class KpiCall(BaseModel):
    """One KPI card bound directly to a single cell (and optional prior cell) of a query result."""

    model_config = ConfigDict(extra="forbid")
    source: int = Field(ge=1, description="The number of the query-result source holding the KPI.")
    label: str = Field(min_length=1, max_length=80, description="Short KPI card label.")
    value_column: str = Field(
        min_length=1, max_length=200, description="Value column name in that query result."
    )
    row_column: str | None = Field(
        default=None, max_length=200, description="Optional label column used to match the KPI row."
    )
    row_match: str | None = Field(
        default=None,
        max_length=200,
        description="Optional row label value when the source has multiple rows.",
    )
    prior_column: str | None = Field(
        default=None,
        max_length=200,
        description="Optional prior-period value column on the same row for a computed delta.",
    )
    context: str | None = Field(
        default=None,
        max_length=80,
        description="Optional short denominator or scope cue for the metric.",
    )


class BarPanelCall(figures.BarCall):
    kind: Literal["bar"] = "bar"
    span: Literal["half", "full"] = "half"


class LinePanelCall(figures.LineCall):
    kind: Literal["line"] = "line"
    span: Literal["half", "full"] = "half"


class TablePanelCall(figures.TableCall):
    kind: Literal["table"] = "table"
    span: Literal["half", "full"] = "full"


PanelCall = Annotated[BarPanelCall | LinePanelCall | TablePanelCall, Field(discriminator="kind")]


class TabCall(BaseModel):
    """One dashboard tab containing a bento grid of server-bound panels."""

    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=40, description="Short tab label.")
    panels: list[PanelCall] = Field(min_length=1, max_length=MAX_PANELS_PER_TAB)


class NoteCall(BaseModel):
    """One short methodological or coverage note tied to a numbered source."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=240)
    source: int = Field(ge=1)


class DashboardCall(BaseModel):
    """Declarative multi-panel dashboard referencing numbered query-result sources."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=140, description="Concise dashboard title.")
    headline: str | None = Field(
        default=None,
        max_length=HEADLINE_CHARS,
        description="Optional takeaway headline; every number must come from the bound data.",
    )
    subtitle: str | None = Field(
        default=None,
        max_length=140,
        description="Optional scope subtitle such as population and time range.",
    )
    kpis: list[KpiCall] = Field(default_factory=list, max_length=MAX_KPIS)
    tabs: list[TabCall] = Field(min_length=1, max_length=MAX_TABS)
    notes: list[NoteCall] = Field(default_factory=list, max_length=MAX_NOTES)


DASHBOARD_TOOL = {
    "name": DASHBOARD_TOOL_NAME,
    "description": (
        "Compose a server-bound multi-panel analytical dashboard (KPI strip, tabs, bar/line "
        "charts and tables) from query-result sources. Not for single charts, policy matrices "
        "or narrative-only diagrams."
    ),
    "parameters": DashboardCall.model_json_schema(),
}


class KpiContent(BaseModel):
    """One bound KPI card with exact workbook displayed text, cell address and optional delta."""

    label: str
    value: float
    shown: str
    cell: str | None = None
    worksheet: str = ""
    source: int
    unit: str | None = None
    prior_label: str | None = None
    prior_shown: str | None = None
    prior_cell: str | None = None
    delta_text: str | None = None
    direction: Literal["up", "down", "flat"] | None = None
    context: str | None = None


class PanelContent(BaseModel):
    """One materialized panel inside a dashboard tab."""

    id: str
    span: Literal["half", "full"] = "half"
    figure: dict


class TabContent(BaseModel):
    """One materialized dashboard tab."""

    id: str
    label: str
    panels: list[PanelContent]


class NoteContent(BaseModel):
    text: str
    source: int


class DashboardContent(BaseModel):
    """A composable server-bound dashboard as saved and rendered in the Insight Canvas."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["dashboard"] = "dashboard"
    status: Literal["ready"] = "ready"
    title: str
    headline: str | None = None
    subtitle: str | None = None
    kpis: list[KpiContent] = []
    tabs: list[TabContent]
    notes: list[NoteContent] = []
    sources: list[int]
    documents: dict[str, str]
    caveats: list[str] = []


def _query_result(source_num: int, sources: list[dict], results: dict[str, dict]) -> dict:
    if not 1 <= source_num <= len(sources):
        raise figures.FigureRefused(f"Source {source_num} is not in this answer.")
    result = results.get(sources[source_num - 1].get("result_key") or "")
    if result is None:
        raise figures.FigureRefused(f"Source {source_num} has no typed spreadsheet result.")
    return result


def _find_value_column(name: str, result: dict) -> tuple[int, int, dict]:
    by_name = {c["name"]: (at, c) for at, c in enumerate(result["columns"])}
    if name not in by_name:
        raise figures.FigureRefused(f"Column {name} is not in the query result.")
    at, col = by_name[name]
    if col["kind"] == "shown":
        stored_val = (col.get("stored") or col["name"]).removesuffix("_shown")
        match = next(
            (
                (i, c)
                for i, c in enumerate(result["columns"])
                if c["kind"] == "value" and (c.get("stored") or c["name"]) == stored_val
            ),
            None,
        )
        if match is None:
            raise figures.FigureRefused(f"Column {name} has no numeric column.")
        at, col = match
    if col["kind"] != "value":
        raise figures.FigureRefused(f"Column {name} is not a numeric value column.")
    stored = col.get("stored") or col["name"]
    shown_at = next(
        (
            i
            for i, c in enumerate(result["columns"])
            if c["kind"] == "shown" and (c.get("stored") or c["name"]) == f"{stored}_shown"
        ),
        None,
    )
    if shown_at is None:
        raise figures.FigureRefused(f"Column {name} has no displayed text column.")
    return at, shown_at, col


def _pick_row(call: KpiCall, result: dict) -> list:
    rows = result["rows"]
    if not rows:
        raise figures.FigureRefused(f"Source {call.source} returned no rows.")
    if len(rows) == 1 and not call.row_match:
        return rows[0]
    if not call.row_match:
        return rows[0]
    wanted = call.row_match.strip().casefold()
    label_indices = [
        at
        for at, col in enumerate(result["columns"])
        if col["kind"] == "label" and (not call.row_column or col["name"] == call.row_column)
    ]
    for record in rows:
        if any(str(record[at] or "").strip().casefold() == wanted for at in label_indices):
            return record
    raise figures.FigureRefused(f"Row '{call.row_match}' was not found in source {call.source}.")


def _bind_kpi(
    call: KpiCall, sources: list[dict], results: dict[str, dict]
) -> tuple[KpiContent, list[float]]:
    result = _query_result(call.source, sources, results)
    record = _pick_row(call, result)
    val_at, shown_at, col = _find_value_column(call.value_column, result)
    val = record[val_at]
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        raise figures.FigureRefused(f"KPI {call.label} has no numeric value.")
    shown = str(record[shown_at]) if record[shown_at] not in (None, "") else str(val)
    row_at = next((i for i, c in enumerate(result["columns"]) if c["kind"] == "row"), None)
    row_num = record[row_at] if row_at is not None else None
    cell = f"{col['letter']}{row_num}" if col.get("letter") and isinstance(row_num, int) else None
    shared = [
        str(record[i])
        for i, c in enumerate(result["columns"])
        if c["kind"] == "label" and record[i]
    ]
    unit = infer_unit([col], shared)
    numbers = [float(val)]
    prior_label = prior_shown = prior_cell = delta_text = direction = None
    if call.prior_column:
        p_at, p_shown_at, p_col = _find_value_column(call.prior_column, result)
        p_val = record[p_at]
        if isinstance(p_val, (int, float)) and not isinstance(p_val, bool):
            prior_shown = (
                str(record[p_shown_at]) if record[p_shown_at] not in (None, "") else str(p_val)
            )
            prior_label = figures._plain(
                (p_col.get("header") or call.prior_column).split(" / ")[-1]
            )
            prior_cell = (
                f"{p_col['letter']}{row_num}"
                if p_col.get("letter") and isinstance(row_num, int)
                else None
            )
            delta = float(val) - float(p_val)
            places = len(shown.split(".")[1]) if "." in shown else 0
            rounded = round(delta, places)
            direction = "up" if rounded > 0 else "down" if rounded < 0 else "flat"
            delta_text = format_delta(delta, unit, places, signed=True)
            numbers.extend([float(p_val), abs(delta)])
    kpi = KpiContent(
        label=call.label.strip(),
        value=float(val),
        shown=shown,
        cell=cell,
        worksheet=result.get("worksheet") or "",
        source=call.source,
        unit=unit,
        prior_label=prior_label,
        prior_shown=prior_shown,
        prior_cell=prior_cell,
        delta_text=delta_text,
        direction=direction,
        context=call.context.strip() if call.context else None,
    )
    return kpi, numbers


def _bind_panel(panel: PanelCall, sources: list[dict], results: dict[str, dict]) -> dict:
    args = panel.model_dump(exclude={"kind", "span"})
    if panel.kind == "bar":
        return figures.bar(args, sources, results)
    if panel.kind == "line":
        return figures.line(args, sources, results)
    return figures.table(args, sources, results)


def _panel_numbers(content: dict) -> tuple[list[str], list[float]]:
    texts = [content.get("title", ""), content.get("subtitle") or ""]
    numbers: list[float] = []
    if content["kind"] == "bar":
        texts.extend(item["label"] for item in content["categories"])
        for series in content["series"]:
            texts.extend(t for t in series["shown"] if t)
            numbers.extend(v for v in series["values"] if v is not None)
    elif content["kind"] == "line":
        texts.extend(content["periods"])
        for line in content["lines"]:
            texts.append(line["name"])
            texts.extend(t for t in line["shown"] if t)
            numbers.extend(v for v in line["values"] if v is not None)
    elif content["kind"] == "table":
        for row in content["rows"]:
            texts.extend(t for t in row["text"] if t)
            numbers.extend(v for v in row["values"] if v is not None)
    return texts, numbers


def materialize(arguments: dict, sources: list[dict], results: dict[str, dict]) -> dict:
    """Materialize a server-bound composable dashboard from numbered query results."""
    try:
        call = DashboardCall.model_validate(arguments)
    except ValidationError:
        raise figures.FigureRefused("The dashboard specification was incomplete.") from None
    kpis: list[KpiContent] = []
    caveats: list[str] = []
    all_texts: list[str] = [call.title, call.subtitle or ""]
    all_numbers: list[float] = []
    cited: set[int] = set()
    for item in call.kpis:
        try:
            bound, nums = _bind_kpi(item, sources, results)
            kpis.append(bound)
            cited.add(bound.source)
            all_texts.extend([bound.label, bound.shown, bound.prior_shown or ""])
            all_numbers.extend(nums)
        except figures.FigureRefused as reason:
            caveats.append(f"Omitted KPI '{item.label}': {reason}")
    tabs: list[TabContent] = []
    for t_idx, tab in enumerate(call.tabs):
        panels: list[PanelContent] = []
        for p_idx, panel in enumerate(tab.panels):
            try:
                built = _bind_panel(panel, sources, results)
                panels.append(PanelContent(id=f"t{t_idx}-p{p_idx}", span=panel.span, figure=built))
                cited.update(figures.cited(built))
                texts, nums = _panel_numbers(built)
                all_texts.extend(texts)
                all_numbers.extend(nums)
            except figures.FigureRefused as reason:
                caveats.append(f"Omitted panel in '{tab.label}': {reason}")
        if panels:
            tabs.append(TabContent(id=f"tab-{t_idx}", label=tab.label.strip(), panels=panels))
    if not tabs:
        raise figures.FigureRefused("None of the dashboard panels could be bound from the results.")
    notes = [
        NoteContent(text=note.text.strip(), source=note.source)
        for note in call.notes
        if 1 <= note.source <= len(sources)
    ]
    cited.update(note.source for note in notes)
    sorted_cited = sorted(cited)
    headline = verify_headline(call.headline, all_texts, all_numbers, [len(kpis), len(tabs)])
    content = DashboardContent(
        title=call.title.strip(),
        headline=headline,
        subtitle=call.subtitle.strip() if call.subtitle else None,
        kpis=kpis,
        tabs=tabs,
        notes=notes,
        sources=sorted_cited,
        documents={str(n): sources[n - 1].get("filename", "") for n in sorted_cited},
        caveats=caveats,
    ).model_dump()
    if len(json.dumps(content, ensure_ascii=False)) > MAX_DASHBOARD_BYTES:
        raise figures.FigureRefused("The dashboard is too large to draw.")
    return content
