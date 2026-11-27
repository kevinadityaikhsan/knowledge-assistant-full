import type { ActivityMessage } from "@ag-ui/core";

import { gridText, tableGrid } from "@/lib/figure-grid";

export const FIGURE_TYPE = "knowledge-figure";

export interface FigureSeries {
  name: string;
  values: (number | null)[];
  /** The workbook's displayed text for each value, printed as it is. */
  shown: (string | null)[];
  /** The worksheet cell each value came from. */
  cells: (string | null)[];
}

export interface FigureExtreme {
  label: string;
  value: number;
  shown: string;
}

export interface BarInsights {
  highest?: FigureExtreme | null;
  lowest?: FigureExtreme | null;
  spread?: number | null;
  spread_text?: string | null;
  multiple?: number | null;
  mean?: number | null;
  baseline_label?: string | null;
  baseline_value?: number | null;
  baseline_shown?: string | null;
}

export interface BarFigure {
  kind: "bar";
  status: "ready";
  title: string;
  /** Optional server-verified takeaway headline displayed above the deterministic title. */
  headline?: string | null;
  /** The heading level every series shares, stated once. */
  subtitle?: string | null;
  /** Shared display unit for axis cues and delta formatting without altering displayed cells. */
  unit?: string | null;
  category: string;
  source: { n: number; document: string; worksheet: string };
  categories: { label: string; row: number }[];
  series: FigureSeries[];
  /** The series that sorts the bars, largest first, or null for the result's order. */
  order: number | null;
  highlight?: string | null;
  baseline?: string | null;
  insights?: BarInsights | null;
  caveats: string[];
  /** The rows of the categories an edit chose to show, or null for all of them. */
  selected?: number[] | null;
}

export interface FigureLine {
  name: string;
  row: number;
  values: (number | null)[];
  shown: (string | null)[];
  cells: (string | null)[];
}

export interface LineDelta {
  name: string;
  first_period: string;
  last_period: string;
  first_shown: string;
  last_shown: string;
  delta: number;
  delta_text: string;
  pct_change?: number | null;
  direction: "up" | "down" | "flat";
}

export interface LineInsights {
  series_deltas: LineDelta[];
  highest_latest?: FigureExtreme | null;
  lowest_latest?: FigureExtreme | null;
  largest_move?: LineDelta | null;
}

export interface LineFigure {
  kind: "line";
  status: "ready";
  title: string;
  /** Optional server-verified takeaway headline displayed above the deterministic title. */
  headline?: string | null;
  /** The heading level every period shares, stated once. */
  subtitle?: string | null;
  /** Shared display unit for axis cues and delta formatting without altering displayed cells. */
  unit?: string | null;
  category: string;
  source: { n: number; document: string; worksheet: string };
  /** The period headers, earliest first. */
  periods: string[];
  lines: FigureLine[];
  highlight?: string | null;
  baseline?: string | null;
  insights?: LineInsights | null;
  caveats: string[];
}

export interface TableFigure {
  kind: "table";
  status: "ready";
  title: string;
  /** The heading level every value column shares, stated once. */
  subtitle?: string | null;
  unit?: string | null;
  source: { n: number; document: string; worksheet: string };
  columns: { name: string; kind: "label" | "value" }[];
  /** Each row's text per column, with a value's number and worksheet cell. */
  rows: { row: number; text: (string | null)[]; values: (number | null)[]; cells: (string | null)[] }[];
  caveats: string[];
}

export interface MatrixPoint {
  /** The passage's own point or sentence holding a verified quotation. */
  text: string;
  heading: string;
  section: string | null;
  source: number;
  page: number | null;
}

export interface MatrixCell {
  /** The cell's verified points, empty when none was found in the selected passages. */
  points: MatrixPoint[];
}

export interface MatrixFigure {
  kind: "matrix";
  status: "ready";
  title: string;
  rows: string[];
  columns: string[];
  cells: MatrixCell[][];
  sources: number[];
  /** Each cited passage's document, by source number. */
  documents: Record<string, string>;
  caveats: string[];
}

export interface DashboardKpi {
  label: string;
  value: number;
  shown: string;
  cell?: string | null;
  worksheet: string;
  source: number;
  unit?: string | null;
  prior_label?: string | null;
  prior_shown?: string | null;
  prior_cell?: string | null;
  delta_text?: string | null;
  direction?: "up" | "down" | "flat" | null;
  context?: string | null;
}

export interface DashboardPanel {
  id: string;
  span: "half" | "full";
  figure: BarFigure | LineFigure | TableFigure;
}

export interface DashboardTab {
  id: string;
  label: string;
  panels: DashboardPanel[];
}

export interface DashboardNote {
  text: string;
  source: number;
}

export interface DashboardFigure {
  kind: "dashboard";
  status: "ready";
  title: string;
  headline?: string | null;
  subtitle?: string | null;
  kpis: DashboardKpi[];
  tabs: DashboardTab[];
  notes: DashboardNote[];
  sources: number[];
  documents: Record<string, string>;
  caveats: string[];
}

export type FigureKind = "bar" | "line" | "table" | "matrix" | "dashboard";

export type FigureContent = BarFigure | LineFigure | TableFigure | MatrixFigure | DashboardFigure | { kind: FigureKind; status: "pending" } | { kind: FigureKind; status: "refused"; note: string };

export function isFigure(activity: Pick<ActivityMessage, "activityType">): boolean {
  return activity.activityType === FIGURE_TYPE;
}

/** The source numbers that the ready figures among these activities draw from. */
export function figureSources(activities: Pick<ActivityMessage, "activityType" | "content">[]): number[] {
  return activities.flatMap((item) => {
    const content = item.content as FigureContent;
    if (!isFigure(item) || content.status !== "ready") return [];
    return content.kind === "matrix" || content.kind === "dashboard" ? content.sources : [content.source.n];
  });
}

const clean = (text: string | null | undefined) => (text ?? "").replace(/[\t\r\n]+/g, " ").trim();

/** A ready figure as plain text: tab-separated rows for a table, one line per point otherwise. */
export function figureText(content: FigureContent): string {
  if (content.status !== "ready") return "";
  if (content.kind === "dashboard") {
    const parts: string[] = [content.headline || content.title];
    if (content.kpis.length) {
      parts.push(content.kpis.map((k) => `${k.label}: ${k.shown}${k.delta_text ? ` (${k.delta_text})` : ""}`).join("; "));
    }
    for (const tab of content.tabs) {
      for (const panel of tab.panels) parts.push(figureText(panel.figure));
    }
    return parts.filter(Boolean).join("\n\n");
  }
  if (content.kind === "table") return gridText(tableGrid(content, false));
  if (content.kind === "matrix") {
    return content.rows.flatMap((row, at) => content.columns.map((column, index) => {
      const cell = content.cells[at][index];
      const points = cell.points.map((point) => `${clean(point.text)} [${point.source}]`).join("; ");
      return `${row} · ${column}: ${points || "Not verified from the selected passages"}`;
    })).join("\n");
  }
  if (content.kind === "line") {
    return content.lines.map((line) => `${line.name}: ${content.periods.map((period, at) =>
      `${clean(period)} ${line.values[at] === null ? "missing" : clean(line.shown[at])}`).join("; ")}`).join("\n");
  }
  return content.categories.map((category, at) => `${category.label}: ${content.series.map((series) =>
    `${series.name} ${series.values[at] === null ? "missing" : clean(series.shown[at])}`).join("; ")}`).join("\n");
}
