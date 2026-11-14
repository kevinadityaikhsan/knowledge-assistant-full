import type { ActivityMessage } from "@ag-ui/core";
import type { Citation } from "@/lib/types";

export type ControlState = Record<string, string | number | boolean | null>;

export interface VisualizationPage {
  items: { id: string; title: string; parent_id: string | null; created_at: string }[];
  has_more: boolean;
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
