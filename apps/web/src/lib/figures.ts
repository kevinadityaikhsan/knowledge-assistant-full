import type { ActivityMessage } from "@ag-ui/core";

import { gridText, visualGrid } from "@/lib/figure-grid";

export const FIGURE_TYPE = "knowledge-figure";

export type ChartForm = "bar" | "grouped_bar" | "dumbbell" | "stacked_bar" | "line" | "small_multiples";
export type VisualForm = ChartForm | "table" | "stat" | "matrix" | "overview";

export interface ChartItem {
  label: string;
  row: number;
  emphasized?: boolean;
}

export interface ChartSeries {
  name: string;
  values: (number | null)[];
  shown: string[];
  cells: (string | null)[];
  emphasized?: boolean;
  reference?: boolean;
  color_slot: number;
}

export interface ReferenceLine {
  label: string;
  value: number;
  shown: string;
}

export interface ChartSpec {
  form: ChartForm;
  title: string;
  view_title?: string;
  caption: string;
  unit: string;
  type: string;
  x_label: string;
  items: ChartItem[];
  series: ChartSeries[];
  reference_line?: ReferenceLine | null;
  palette_mode: "emphasis" | "sequential" | "categorical";
  y_range?: [number, number] | null;
  y_interval?: number | null;
  series_y_axes?: ([number, number, number] | null)[] | null;
  end_labels: boolean;
  show_legend: boolean;
  height: number;
  facts: string[];
}

export interface TableSpec {
  form: "table";
  title: string;
  view_title?: string;
  caption: string;
  columns: { name: string; label: string; numeric: boolean }[];
  rows: { row: number; text: string[]; cells: (string | null)[] }[];
  facts: string[];
}

export interface StatSpec {
  form: "stat";
  title: string;
  view_title?: string;
  caption: string;
  stat: {
    label: string;
    value: number;
    shown: string;
    cell?: string | null;
    change?: string | null;
    change_period?: string | null;
  };
  facts: string[];
}

export interface MatrixPoint {
  text: string;
  quote?: string;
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

export interface MatrixSpec {
  form: "matrix";
  title: string;
  caption: string;
  matrix: MatrixBlock;
  facts: string[];
}

export type SubViewSpec = ChartSpec | TableSpec | StatSpec;

export interface OverviewSpec {
  form: "overview";
  title: string;
  caption: string;
  views: SubViewSpec[];
  facts: string[];
}

export type RenderSpec = ChartSpec | TableSpec | StatSpec | MatrixSpec | OverviewSpec;

export interface VisualState {
  question?: string;
  task?: string;
  sql?: string;
  tables?: { alias: string; document_id: string; document: string; table: string; worksheet: string }[];
  x?: string;
  y?: string[];
  series?: string | null;
  focus?: string[] | null;
  form?: string;
  items?: string[];
  views?: VisualState[];
}

export type VisualContent = RenderSpec & {
  kind: "visual";
  status: "ready";
  sources: number[];
  documents: Record<string, string>;
  state?: VisualState;
};

export type FigureContent = VisualContent;

export function isFigure(activity: Pick<ActivityMessage, "activityType">): boolean {
  return activity.activityType === FIGURE_TYPE;
}

export function isChartForm(form: string): form is ChartForm {
  return form === "bar" || form === "grouped_bar" || form === "dumbbell" || form === "stacked_bar" || form === "line" || form === "small_multiples";
}

/** The source numbers that the ready visuals among these activities draw from. */
export function figureSources(activities: Pick<ActivityMessage, "activityType" | "content">[]): number[] {
  return activities.flatMap((item) => {
    const content = item.content as Partial<VisualContent>;
    if (!isFigure(item) || content.status !== "ready" || !Array.isArray(content.sources)) return [];
    return content.sources;
  });
}

/** A ready visual as plain text across its render spec. */
export function figureText(content: VisualContent): string {
  if (content.status !== "ready") return "";
  if (content.form === "overview") return [content.title, ...content.facts].join("\n");
  return gridText(visualGrid(content, false));
}
