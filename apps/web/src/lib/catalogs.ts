"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import type { CatalogEntry, Space } from "@/lib/types";

export const DEFAULT_SPACE_ID = "default";

export function useSpaces(enabled = true) {
  return useQuery({ queryKey: ["spaces"], queryFn: () => api<Space[]>("/spaces"), enabled });
}

export function useGroups() {
  return useQuery({ queryKey: ["groups"], queryFn: () => api<CatalogEntry[]>("/groups") });
}

export function useSpaceNames(): Record<string, string> {
  const { data } = useSpaces();
  return Object.fromEntries((data ?? []).map(({ id, name }) => [id, name]));
}
