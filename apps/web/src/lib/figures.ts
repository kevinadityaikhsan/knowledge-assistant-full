import type { ActivityMessage } from "@ag-ui/core";

export const FIGURE_TYPE = "knowledge-figure";

export interface FigureSeries {
  name: string;
  values: (number | null)[];
  /** The workbook's displayed text for each value, printed as it is. */
  shown: (string | null)[];
  /** The worksheet cell each value came from. */
  cells: (string | null)[];
}

export interface BarFigure {
  kind: "bar";
  status: "ready";
  title: string;
  category: string;
  source: { n: number; document: string; worksheet: string };
  categories: { label: string; row: number }[];
  series: FigureSeries[];
  /** The series that sorts the bars, largest first, or null for the result's order. */
  order: number | null;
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

export interface LineFigure {
  kind: "line";
  status: "ready";
  title: string;
  category: string;
  source: { n: number; document: string; worksheet: string };
  /** The period headers, earliest first. */
  periods: string[];
  lines: FigureLine[];
  caveats: string[];
}

export interface TableFigure {
  kind: "table";
  status: "ready";
  title: string;
  source: { n: number; document: string; worksheet: string };
  columns: { name: string; kind: "label" | "value" }[];
  /** Each row's text per column, with a value's number and worksheet cell. */
  rows: { row: number; text: (string | null)[]; values: (number | null)[]; cells: (string | null)[] }[];
  caveats: string[];
}

export interface MatrixCell {
  /** The passage's whole sentence holding the verified quotation, or null when unverified. */
  clause: string | null;
  heading: string | null;
  section: string | null;
  source: number | null;
  page: number | null;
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

export type FigureKind = "bar" | "line" | "table" | "matrix";

export type FigureContent = BarFigure | LineFigure | TableFigure | MatrixFigure | { kind: FigureKind; status: "pending" } | { kind: FigureKind; status: "refused"; note: string };

export function isFigure(activity: Pick<ActivityMessage, "activityType">): boolean {
  return activity.activityType === FIGURE_TYPE;
}

/** The source numbers that the ready figures among these activities draw from. */
export function figureSources(activities: Pick<ActivityMessage, "activityType" | "content">[]): number[] {
  return activities.flatMap((item) => {
    const content = item.content as FigureContent;
    if (!isFigure(item) || content.status !== "ready") return [];
    return content.kind === "matrix" ? content.sources : [content.source.n];
  });
}

const clean = (text: string | null | undefined) => (text ?? "").replace(/[\t\r\n]+/g, " ").trim();

/** A ready figure as plain text: tab-separated rows for a table, one line per point otherwise. */
export function figureText(content: FigureContent): string {
  if (content.status !== "ready") return "";
  if (content.kind === "table") {
    const shown = (row: TableFigure["rows"][number]) =>
      row.text.map((text, at) => content.columns[at].kind === "value" && row.values[at] === null ? "Missing" : text);
    const rows = [content.columns.map((column) => column.name), ...content.rows.map(shown)];
    return rows.map((cells) => cells.map(clean).join("\t")).join("\n");
  }
  if (content.kind === "matrix") {
    return content.rows.flatMap((row, at) => content.columns.map((column, index) => {
      const cell = content.cells[at][index];
      return `${row} · ${column}: ${cell.clause ? `${clean(cell.clause)} [${cell.source}]` : "Not verified from the selected passages"}`;
    })).join("\n");
  }
  if (content.kind === "line") {
    return content.lines.map((line) => `${line.name}: ${content.periods.map((period, at) =>
      `${clean(period)} ${line.values[at] === null ? "missing" : clean(line.shown[at])}`).join("; ")}`).join("\n");
  }
  return content.categories.map((category, at) => `${category.label}: ${content.series.map((series) =>
    `${series.name} ${series.values[at] === null ? "missing" : clean(series.shown[at])}`).join("; ")}`).join("\n");
}
