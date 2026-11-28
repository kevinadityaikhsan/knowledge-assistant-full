import type { ActivityMessage } from "@ag-ui/core";

import { gridText, tableGrid } from "@/lib/figure-grid";

export const FIGURE_TYPE = "knowledge-figure";

export type Provenance = "cells" | "sql" | "passage";

export interface SourceRef {
  n: number;
  document: string;
  worksheet: string;
  page?: number | null;
}

export interface KpiItem {
  label: string;
  value: number;
  shown: string;
  unit?: string | null;
  cell?: string | null;
  provenance: Provenance;
  source: SourceRef;
  prior_label?: string | null;
  prior_shown?: string | null;
  prior_cell?: string | null;
  delta_text?: string | null;
  direction?: "up" | "down" | "flat" | null;
  context?: string | null;
}

export interface KpiRowBlock {
  kind: "kpi_row";
  items: KpiItem[];
}

export interface BarSeries {
  name: string;
  values: (number | null)[];
  shown: (string | null)[];
  cells: (string | null)[];
}

export interface BarBlock {
  kind: "bar";
  title: string;
  subtitle?: string | null;
  unit?: string | null;
  category: string;
  provenance: Provenance;
  source: SourceRef;
  categories: { label: string; row: number }[];
  series: BarSeries[];
  sort: "source" | "largest";
  highlight?: string | null;
  baseline?: string | null;
  caveats: string[];
}

export interface LineSeries {
  name: string;
  row: number;
  values: (number | null)[];
  shown: (string | null)[];
  cells: (string | null)[];
  delta_text?: string | null;
  direction?: "up" | "down" | "flat" | null;
}

export interface LineBlock {
  kind: "line";
  title: string;
  subtitle?: string | null;
  unit?: string | null;
  category: string;
  provenance: Provenance;
  source: SourceRef;
  periods: string[];
  lines: LineSeries[];
  highlight?: string | null;
  baseline?: string | null;
  caveats: string[];
}

export interface TableColumn {
  name: string;
  kind: "label" | "value";
}

export interface TableRow {
  row: number;
  text: (string | null)[];
  values: (number | null)[];
  cells: (string | null)[];
}

export interface TableBlock {
  kind: "table";
  title: string;
  subtitle?: string | null;
  unit?: string | null;
  provenance: Provenance;
  source: SourceRef;
  columns: TableColumn[];
  rows: TableRow[];
  caveats: string[];
}

export interface MatrixPoint {
  text: string;
  heading: string;
  section: string | null;
  source: number;
  page: number | null;
}

export interface MatrixCell {
  points: MatrixPoint[];
}

export interface MatrixBlock {
  kind: "matrix";
  title: string;
  rows: string[];
  columns: string[];
  cells: MatrixCell[][];
  sources: number[];
  caveats: string[];
}

export type VisualBlock = KpiRowBlock | BarBlock | LineBlock | TableBlock | MatrixBlock;

export interface VisualNote {
  text: string;
  source: number;
}

export interface VisualContent {
  kind: "visual";
  status: "ready";
  title: string;
  subtitle?: string | null;
  blocks: VisualBlock[];
  notes: VisualNote[];
  sources: number[];
  documents: Record<string, string>;
  caveats: string[];
}

export type FigureContent = VisualContent;

export function isFigure(activity: Pick<ActivityMessage, "activityType">): boolean {
  return activity.activityType === FIGURE_TYPE;
}

/** The source numbers that the ready visuals among these activities draw from. */
export function figureSources(activities: Pick<ActivityMessage, "activityType" | "content">[]): number[] {
  return activities.flatMap((item) => {
    const content = item.content as Partial<VisualContent>;
    if (!isFigure(item) || content.status !== "ready" || !Array.isArray(content.sources)) return [];
    return content.sources;
  });
}

const clean = (text: string | null | undefined) => (text ?? "").replace(/[\t\r\n]+/g, " ").trim();

function blockText(block: VisualBlock): string {
  if (block.kind === "kpi_row") {
    return block.items.map((k) => `${k.label}: ${k.shown}${k.delta_text ? ` (${k.delta_text})` : ""}`).join("; ");
  }
  if (block.kind === "table") return gridText(tableGrid(block, false));
  if (block.kind === "matrix") {
    return block.rows.flatMap((row, at) => block.columns.map((column, index) => {
      const cell = block.cells[at][index];
      const points = cell.points.map((point) => `${clean(point.text)} [${point.source}]`).join("; ");
      return `${row} · ${column}: ${points || "Not verified from the selected passages"}`;
    })).join("\n");
  }
  if (block.kind === "line") {
    return block.lines.map((line) => `${line.name}: ${block.periods.map((period, at) =>
      `${clean(period)} ${line.values[at] === null ? "missing" : clean(line.shown[at])}`).join("; ")}`).join("\n");
  }
  return block.categories.map((category, at) => `${category.label}: ${block.series.map((series) =>
    `${series.name} ${series.values[at] === null ? "missing" : clean(series.shown[at])}`).join("; ")}`).join("\n");
}

/** A ready visual as plain text across all of its blocks. */
export function figureText(content: VisualContent): string {
  if (content.status !== "ready") return "";
  const parts = content.blocks.map(blockText).filter(Boolean);
  return content.blocks.length > 1 ? [content.title, ...parts].join("\n\n") : parts.join("\n\n");
}
