"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import type { CatalogEntry, Space, SpaceId } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

export const DEFAULT_SPACE_ID = "default";

export function useSpaces(enabled = true) {
  return useQuery({ queryKey: queryKeys.spaces, queryFn: () => api<Space[]>("/spaces"), enabled });
}

/** The spaces worth choosing: those with active documents, and the one already chosen. */
export function withDocuments(spaces: Space[] | undefined, chosen?: SpaceId | null): Space[] {
  return (spaces ?? []).filter((space) => space.indexed_documents > 0 || space.id === chosen);
}

export function useGroups() {
  return useQuery({ queryKey: queryKeys.groups, queryFn: () => api<CatalogEntry[]>("/groups") });
}

export function useSpaceNames(): Record<string, string> {
  const { data } = useSpaces();
  return Object.fromEntries((data ?? []).map(({ id, name }) => [id, name]));
}
