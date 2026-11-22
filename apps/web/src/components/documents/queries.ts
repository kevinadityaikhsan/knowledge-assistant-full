"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { KnowledgeDocument } from "@/lib/types";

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
