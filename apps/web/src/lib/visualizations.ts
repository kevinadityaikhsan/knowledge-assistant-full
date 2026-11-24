import type { ActivityMessage } from "@ag-ui/core";
import type { Citation } from "@/lib/types";

export type ControlState = Record<string, string | number | boolean | null>;

/** A view family as the chat's listing shows it: its latest version and how many it has. */
export interface VisualizationFamily {
  id: string;
  root_id: string;
  title: string;
  created_at: string;
  versions: number;
}

export interface VisualizationFamilyPage {
  items: VisualizationFamily[];
  has_more: boolean;
}

export interface VisualizationVersion {
  id: string;
  title: string;
  parent_id: string | null;
  created_at: string;
}

/** A family's versions, newest first. */
export interface VisualizationVersionPage {
  items: VisualizationVersion[];
  has_more: boolean;
  /** The chat the family belongs to. */
  chatroom_id: string;
}

export interface Visualization {
  id: string;
  title: string;
  activities: ActivityMessage[];
  read_only: boolean;
  view: { state: Record<string, ControlState> };
  revision: number;
  updated_at: string;
  citations: Citation[];
}
