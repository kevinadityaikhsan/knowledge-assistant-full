import type { ActivityMessage } from "@ag-ui/core";
import { figureGrid, gridText } from "@/lib/figure-grid";

export const FIGURE_TYPE = "knowledge-figure";

export type ChartForm = "bar" | "grouped-bar" | "dumbbell" | "line" | "small-multiples" | "stacked-bar";
export interface Point {
  value: number | string | null;
  shown: string;
  cell: string | null;
  emphasis: boolean;
}
export interface Axis { min: number; max: number }
export interface Series {
  name: string;
  unit: string;
  period?: string | null;
  points: Point[];
  emphasis: boolean;
  axis?: Axis;
}
interface View {
  title: string;
  caption: string;
  sources: number[];
  facts: unknown[];
}
export interface DataView extends View {
  form: ChartForm | "table" | "stat";
  items: string[];
  item_cells?: (string | null)[];
  series: Series[];
  x_label: string;
  unit: string;
  axis?: Axis;
  height: number;
  reference?: {
    labels: string[];
    value: number | null;
    name: string;
    shown?: string;
    cell?: string | null;
    item_cell?: string | null;
  };
  stat_change?: { period: string; value: number };
  state: { sql: string; task: string; focus?: string[]; tables?: {alias: string}[] };
}
export interface MatrixView extends View {
  form: "matrix";
  rows: string[];
  columns: string[];
  cells: { points: { text: string; source: number }[] }[][];
}
export type RenderView = DataView | MatrixView;
export interface FigureContent {
  kind: "visual";
  status: "ready";
  title: string;
  views: RenderView[];
  sources: number[];
}
export type VisualContent = FigureContent;

export function isFigure(activity: Pick<ActivityMessage, "activityType">): boolean {
  return activity.activityType === FIGURE_TYPE;
}

export function figureSources(activities: Pick<ActivityMessage, "activityType" | "content">[]): number[] {
  return activities.flatMap((item) => {
    const content = item.content as Partial<FigureContent>;
    return isFigure(item) && content.status === "ready" && Array.isArray(content.sources) ? content.sources : [];
  });
}

export function figureText(content: FigureContent): string {
  if (content.status !== "ready") return "";
  return content.views?.map((view) => gridText(figureGrid(view, false))).join("\n\n") ?? "";
}
