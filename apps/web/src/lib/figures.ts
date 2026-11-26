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

export type FigureContent = BarFigure | { kind: "bar"; status: "pending" } | { kind: "bar"; status: "refused"; note: string };

export function isFigure(activity: Pick<ActivityMessage, "activityType">): boolean {
  return activity.activityType === FIGURE_TYPE;
}

/** The source numbers that the ready figures among these activities draw from. */
export function figureSources(activities: Pick<ActivityMessage, "activityType" | "content">[]): number[] {
  return activities.flatMap((item) => {
    const content = item.content as FigureContent;
    return isFigure(item) && content.status === "ready" ? [content.source.n] : [];
  });
}
