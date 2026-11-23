import type { ActivityMessage } from "@ag-ui/core";
import type { Citation } from "@/lib/types";

export type ControlState = Record<string, string | number | boolean | null>;

export interface VisualizationVersion {
  id: string;
  title: string;
  parent_id: string | null;
  created_at: string;
}

export interface VisualizationPage {
  items: VisualizationVersion[];
  has_more: boolean;
}

/** Newest first. A parent missing from a loaded page still connects siblings to each other. */
export function visualizationFamilies<T extends { id: string; parent_id: string | null }>(items: T[]): T[][] {
  const roots = new Map<string, string>();
  for (const item of [...items].reverse()) {
    roots.set(item.id, item.parent_id ? roots.get(item.parent_id) ?? item.parent_id : item.id);
  }
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const root = roots.get(item.id)!;
    const group = groups.get(root) ?? [];
    group.push(item);
    groups.set(root, group);
  }
  return [...groups.values()];
}

export interface Visualization {
  id: string;
  title: string;
  activities: ActivityMessage[];
  read_only?: boolean;
  view: { state: Record<string, ControlState> };
  revision: number;
  updated_at: string;
  citations: Citation[];
}
