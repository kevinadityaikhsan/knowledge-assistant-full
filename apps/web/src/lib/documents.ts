import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { DocumentStatus, KnowledgeDocument, Page, SpaceId } from "@/lib/types";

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

/** Every document of a space that an upload can replace. */
export function useReplaceable(space: SpaceId) {
  return useQuery({
    queryKey: queryKeys.documents.list("replaceable", space),
    queryFn: async () => {
      const items: KnowledgeDocument[] = [];
      for (let page = 1, total = 1; items.length < total; page += 1) {
        const found = await api<Page<KnowledgeDocument>>(documentsPath({ statuses: ["indexed", "inactive"], space, page, pageSize: 100 }));
        if (!found.items.length) break;
        items.push(...found.items);
        total = found.total;
      }
      return items;
    },
  });
}

/** The documents in order of the words their names share with `filename`, then by name. */
export function closestNames(documents: KnowledgeDocument[], filename: string): KnowledgeDocument[] {
  const words = (name: string) => new Set(name.replace(/\.[^.]*$/, "").toLowerCase().match(/[\p{L}\p{N}]+/gu));
  const wanted = words(filename);
  return documents
    .map((document) => ({ document, shared: [...words(document.filename)].filter((word) => wanted.has(word)).length }))
    .sort((a, b) => b.shared - a.shared || a.document.filename.localeCompare(b.document.filename))
    .map(({ document }) => document);
}

const MOVING = ["queued", "processing"];

/** A document, read again every two seconds while it is queued or processing. */
export function useDocument(id: string | null) {
  return useQuery({
    queryKey: queryKeys.documents.detail(id ?? ""),
    queryFn: () => api<KnowledgeDocument>(`/documents/${id}`),
    enabled: id !== null,
    refetchInterval: (query) => (MOVING.includes(query.state.data?.status ?? "") ? 2000 : false),
  });
}
