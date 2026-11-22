import type { DocumentStatus, SpaceId } from "@/lib/types";

/** The filters of a documents list request. */
interface DocumentFilters {
  statuses?: DocumentStatus[];
  space?: SpaceId | null;
  mine?: boolean;
  q?: string;
  page?: number;
  pageSize?: number;
}

/** The documents list request for these filters. */
export function documentsPath({ statuses = [], space, mine, q, page = 1, pageSize = 20 }: DocumentFilters): string {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  statuses.forEach((status) => params.append("status", status));
  if (space) params.set("space_id", space);
  if (mine) params.set("mine", "true");
  if (q) params.set("q", q);
  return `/documents?${params}`;
}
