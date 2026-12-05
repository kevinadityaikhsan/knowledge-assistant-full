import type { ActivityMessage } from "@ag-ui/core";

import type { Shown } from "@/lib/citation-numbers";

export const FIGURE_TYPE = "knowledge-figure";

/** What the caption line says: the measure, its unit, the scope, and the numbered source. */
export interface Caption {
  measure: string;
  unit: string;
  scope: string;
  source: number | null;
  locator: string;
  note: string;
}

export interface SpecSeries {
  name: string;
  values: (number | null)[];
  shown: (string | null)[];
  cells?: (string | null)[];
  period?: string;
}

export interface SpecTable {
  columns: { name: string; numeric: boolean }[];
  rows: string[][];
  cells: (string | null)[][];
  unit: string;
}

export interface Tile {
  label: string;
  item: string;
  value: string;
  change?: string;
  against?: string;
}

/** The server's render spec: the browser draws it and decides nothing of the design. */
export interface Spec {
  form: "bar" | "grouped" | "dumbbell" | "stacked" | "line" | "table" | "tile";
  axis: string[];
  series: SpecSeries[];
  references: SpecSeries[];
  unit: string;
  caption: Caption;
  title: string;
  table: SpecTable;
  height: number;
  roles?: string[];
  item_roles?: string[] | null;
  legend?: boolean;
  end_labels?: "name" | "value" | null;
  multiples?: boolean;
  axis_range?: { min: number; max: number; step: number };
  panel_ranges?: { min: number; max: number; step: number }[];
  tile?: Tile;
}

export interface VisualView {
  title: string | null;
  spec: Spec;
  facts: Record<string, unknown>;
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

export interface VisualContent {
  kind: "visual";
  status: "ready";
  title: string;
  views: VisualView[];
  matrix?: MatrixBlock | null;
  sources: number[];
  documents: Record<string, string>;
  state: Record<string, unknown>;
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

/** The caption's lines: what is measured and over what, where it comes from, and any note. */
export function captionLines(caption: Caption, documents: Record<string, string>, withDocument: boolean, shown: Shown): string[] {
  const measure = caption.unit ? `${caption.measure} (${caption.unit})` : caption.measure;
  const place = [withDocument ? documents[String(caption.source)] : "", caption.locator].filter(Boolean).join(", ");
  const source = caption.source ? `[${shown(caption.source)}]${place ? ` ${place}` : ""}` : place;
  return [caption.scope ? `${measure}, ${caption.scope}` : measure, source && `Source: ${source}`, caption.note].filter(Boolean);
}

const clean = (text: string | null | undefined) => (text ?? "").replace(/[\t\r\n]+/g, " ").trim();

/** A ready visual as plain text: each view's title, rows and caption, or the matrix's cells. */
export function figureText(content: VisualContent, shown: Shown): string {
  if (content.status !== "ready") return "";
  if (content.matrix) {
    const block = content.matrix;
    return block.rows.flatMap((row, at) => block.columns.map((column, index) => {
      const points = block.cells[at][index].points.map((point) => `${clean(point.text)} [${shown(point.source)}]`).join("; ");
      return `${row} · ${column}: ${points || "Not verified from the selected passages"}`;
    })).join("\n");
  }
  return content.views.map(({ spec }) => [
    spec.title,
    ...spec.table.rows.map((row) => row.map(clean).filter(Boolean).join(": ")),
    ...captionLines(spec.caption, content.documents, true, shown),
  ].join("\n")).join("\n\n");
}
