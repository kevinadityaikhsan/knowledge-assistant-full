"use client";

import { type InfiniteData, replaceEqualDeep, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef } from "react";

import { api } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { MessagePage } from "@/lib/types";

const PAGE_SIZE = 50;
type History = InfiniteData<MessagePage, string>;

function mergeHistory(previous: History | undefined, incoming: MessagePage[], older = false): History {
  const saved = previous?.pages.flatMap(page => page.items) ?? [];
  const byId = new Map(saved.map(message => [message.id, message]));
  const fresh = incoming.flatMap(page => page.items);
  const overlap = saved.findIndex(message => message.id === fresh[0]?.id);
  const prefix = older ? saved : saved.slice(0, Math.max(0, overlap));
  const seen = new Set<string>();
  const items = [...prefix, ...fresh, ...(older ? [] : saved)].filter(message => {
    if (seen.has(message.id)) return false;
    seen.add(message.id);
    return true;
  }).map(message => replaceEqualDeep(byId.get(message.id), message));
  const hasMore = !!incoming.at(-1)?.has_more && (older || saved.length === 0 || !!previous?.pages.at(-1)?.has_more);
  const pages: MessagePage[] = [];
  const pageParams: string[] = [];
  for (let index = 0; index < items.length || index === 0; index += PAGE_SIZE) {
    pages.push({ items: items.slice(index, index + PAGE_SIZE), has_more: index + PAGE_SIZE < items.length || hasMore });
    pageParams.push(index ? items[index - 1].id : "");
  }
  return { pages, pageParams };
}

async function readWindow(roomId: string, stopAt: string | undefined, signal: AbortSignal): Promise<MessagePage[]> {
  const pages: MessagePage[] = [];
  const cursors = new Set<string>();
  let before = "";
  while (true) {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE), ...(before ? { before } : {}) });
    const page = await api<MessagePage>(`/chatrooms/${roomId}/messages?${params}`, { signal });
    const boundary = page.items.findIndex(message => message.id === stopAt);
    pages.push(boundary < 0 ? page : { items: page.items.slice(0, boundary + 1), has_more: page.has_more || boundary < page.items.length - 1 });
    if (!stopAt || boundary >= 0 || !page.has_more) return pages;
    const cursor = page.items.at(-1)?.id;
    if (!cursor || cursors.has(cursor)) throw new Error("The message history could not advance. Reload history to try again.");
    cursors.add(cursor);
    before = cursor;
  }
}

export function useMessageHistory(roomId: string) {
  const cache = useQueryClient();
  const key = useMemo(() => queryKeys.messages.room(roomId), [roomId]);
  const requests = useRef(new Set<AbortController>());
  const mounted = useRef(true);
  const moreInFlight = useRef<Promise<void> | null>(null);
  const recentInFlight = useRef<Promise<void> | null>(null);
  useEffect(() => {
    const active = requests.current;
    mounted.current = true;
    return () => {
      mounted.current = false;
      for (const controller of active) controller.abort();
      void cache.invalidateQueries({ queryKey: key, exact: true, refetchType: "none" });
    };
  }, [cache, key]);

  async function update(older: boolean): Promise<void> {
    if (!mounted.current) { await cache.invalidateQueries({ queryKey: key, exact: true }); return undefined; }
    const controller = new AbortController();
    requests.current.add(controller);
    try {
      await cache.cancelQueries({ queryKey: key, exact: true });
      if (controller.signal.aborted) return undefined;
      const previous = cache.getQueryData<History>(key);
      const before = previous?.pages.at(-1)?.items.at(-1)?.id;
      if (older && (!before || !previous?.pages.at(-1)?.has_more)) return;
      const pages = older
        ? [await api<MessagePage>(`/chatrooms/${roomId}/messages?${new URLSearchParams({ limit: String(PAGE_SIZE), before: before! })}`, { signal: controller.signal })]
        : await readWindow(roomId, previous?.pages[0]?.items[0]?.id, controller.signal);
      if (controller.signal.aborted) return undefined;
      cache.setQueryData<History>(key, current => mergeHistory(current, pages, older));
    } catch (error) {
      if (!controller.signal.aborted) throw error;
      return undefined;
    } finally { requests.current.delete(controller); }
  }
  const earlier = useMutation({ mutationFn: () => update(true) });
  const recent = useMutation({ mutationFn: () => update(false) });
  const history = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) => {
      const previous = cache.getQueryData<History>(key);
      const pages = await readWindow(roomId, previous?.pages.at(-1)?.items.at(-1)?.id, signal);
      if (!signal.aborted) { earlier.reset(); recent.reset(); }
      return mergeHistory(cache.getQueryData<History>(key), pages);
    },
    enabled: !earlier.isPending && !recent.isPending,
    // Message identity follows IDs across page boundaries.
    structuralSharing: false,
  });
  const mutate = earlier.mutateAsync;
  const fetchNextPage = useCallback(async ({ throwOnError = false } = {}) => {
    try {
      moreInFlight.current ??= mutate().finally(() => { moreInFlight.current = null; });
      await moreInFlight.current;
      return { data: cache.getQueryData<History>(key) };
    } catch (error) {
      if (throwOnError) throw error;
      return { data: cache.getQueryData<History>(key) };
    }
  }, [cache, key, mutate]);
  const refreshMutate = recent.mutateAsync;
  const refreshRecent = useCallback(async () => {
    try {
      recentInFlight.current ??= refreshMutate().finally(() => { recentInFlight.current = null; });
      await recentInFlight.current;
      return { data: cache.getQueryData<History>(key) };
    } catch { return { data: cache.getQueryData<History>(key) }; }
  }, [cache, key, refreshMutate]);
  async function refetch() {
    await Promise.allSettled([moreInFlight.current, recentInFlight.current]);
    earlier.reset();
    recent.reset();
    return history.refetch();
  }
  return { ...history, refetch, refreshRecent, fetchNextPage,
    error: history.error ?? recent.error ?? earlier.error,
    hasNextPage: history.data?.pages.at(-1)?.has_more ?? false,
    isFetching: history.isFetching || earlier.isPending || recent.isPending,
    isFetchingNextPage: earlier.isPending };
}
