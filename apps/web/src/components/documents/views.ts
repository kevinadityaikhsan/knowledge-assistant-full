import { SPACES } from "@/lib/format";
import type { DocumentStatus, SpaceId } from "@/lib/types";

export interface DocumentFilters {
  statuses?: DocumentStatus[];
  space?: SpaceId | null;
  mine?: boolean;
  q?: string;
  page?: number;
  pageSize?: number;
}

export function documentsPath({ statuses = [], space, mine, q, page = 1, pageSize = 20 }: DocumentFilters): string {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  statuses.forEach((status) => params.append("status", status));
  if (space) params.set("space_id", space);
  if (mine) params.set("mine", "true");
  if (q) params.set("q", q);
  return `/documents?${params}`;
}

export interface DocumentView {
  title: string;
  description: string;
  statuses: DocumentStatus[];
  mine?: boolean;
  empty: string;
}

/** The lists behind /documents/<view>; the API orders each one (see the list endpoint). */
export const VIEWS: Record<string, DocumentView> = {
  review: {
    title: "Pending review",
    description: "Uploads waiting for an admin, oldest first.",
    statuses: ["pending_review"],
    empty: "Nothing is waiting for review.",
  },
  active: {
    title: "Active",
    description: "Indexed documents that answers use, most recently indexed first.",
    statuses: ["indexed"],
    empty: "No active documents yet.",
  },
  inactive: {
    title: "Inactive",
    description: "Indexed documents an admin took out of answers. Turn one on to use it again.",
    statuses: ["inactive"],
    empty: "No inactive documents.",
  },
  failed: {
    title: "Failed",
    description: "Documents whose indexing failed three times. Retry one to queue it again.",
    statuses: ["failed"],
    empty: "No failed documents.",
  },
  rejected: {
    title: "Rejected",
    description: "Uploads an admin declined, newest first, with the reason.",
    statuses: ["rejected"],
    empty: "No rejected uploads.",
  },
  replaced: {
    title: "Replaced",
    description: "Older versions that a newer upload with the same name replaced.",
    statuses: ["replaced"],
    empty: "No replaced versions.",
  },
  deleted: {
    title: "Deleted",
    description: "Documents removed from the knowledge base. Their records stay for audit.",
    statuses: ["deleted"],
    empty: "No deleted documents.",
  },
  mine: {
    title: "Your uploads",
    description: "Everything you uploaded, newest first.",
    statuses: [],
    mine: true,
    empty: "You haven't uploaded anything yet.",
  },
  all: {
    title: "All documents",
    description: "Every document you can see except deleted ones, newest upload first.",
    statuses: [],
    empty: "No documents match.",
  },
};

export const SPACE_OPTIONS: { value: SpaceId | "all"; label: string }[] = [
  { value: "all", label: "All spaces" },
  ...SPACES.map((space) => ({ value: space.id, label: space.name })),
];
