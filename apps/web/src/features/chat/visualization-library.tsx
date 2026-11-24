"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { ChartNoAxesCombined, ChevronRight, PanelRight } from "lucide-react";
import Link from "next/link";
import { type ReactNode, useRef, useState } from "react";

import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatRelative } from "@/lib/format";
import type { Chatroom } from "@/lib/types";
import { cn } from "@/lib/utils";
import type { VisualizationFamilyPage } from "@/lib/visualizations";
import { queryKeys } from "@/lib/query-keys";

/** A chat's views; one of the chat already shown opens in place of the current history entry. */
function RoomViews({ roomId, active, current }: { roomId: string; active: boolean; current: boolean }) {
  const query = useInfiniteQuery({
    queryKey: queryKeys.visualizations.room(roomId),
    queryFn: ({ pageParam }) => api<VisualizationFamilyPage>(`/chatrooms/${roomId}/visualizations?${new URLSearchParams({ limit: "30", ...(pageParam ? { before: pageParam } : {}) })}`),
    initialPageParam: "",
    getNextPageParam: (page) => page.has_more ? page.items.at(-1)?.id : undefined,
    enabled: active,
  });
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  return <>
    {query.isLoading && <p role="status" className="px-3 py-2 text-xs text-muted-foreground">Loading views…</p>}
    {query.error && <QueryError error={query.error} retry={() => void query.refetch()} />}
    {!query.isLoading && !query.error && items.length === 0 && <p className="px-3 py-2 text-xs text-muted-foreground">No visualizations in this chat.</p>}
    <ul className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-0.5">
      {items.map((item) => <li key={item.id} className="min-w-0">
        <Link href={`/chat/${roomId}?view=${encodeURIComponent(item.id)}`} replace={current} scroll={false} prefetch={false} className="flex min-w-0 gap-2 rounded-md px-3 py-2.5 text-sm transition-colors hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring">
          <ChartNoAxesCombined aria-hidden className="mt-0.5 size-3.5 shrink-0 text-primary" />
          <span className="grid min-w-0 flex-1 gap-1"><span className="line-clamp-2 leading-snug">{item.title}</span><span className="text-xs text-muted-foreground">{formatRelative(item.created_at)}</span></span>
        </Link>
      </li>)}
    </ul>
    {query.hasNextPage && <Button size="sm" variant="ghost" className="mt-1 w-full" disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>{query.isFetchingNextPage ? "Loading…" : "Load more views"}</Button>}
  </>;
}

export function VisualizationChat({ room, selected, active }: { room: Chatroom; selected: boolean; active: boolean }) {
  const [expanded, setExpanded] = useState(false);
  return <li className="min-w-0">
    <button type="button" title={room.title} aria-expanded={expanded} aria-controls={`room-views-${room.id}`} onClick={() => setExpanded(!expanded)} className={cn("flex min-w-0 w-full items-center gap-2 rounded-lg px-2.5 py-3 text-left text-sm transition-colors hover:bg-card focus-visible:outline-2 focus-visible:outline-ring", selected && "bg-card font-medium shadow-xs ring-1 ring-border")}>
      <ChevronRight aria-hidden className={cn("size-3.5 shrink-0 transition-transform motion-reduce:transition-none", expanded && "rotate-90")} />
      <span className="min-w-0 flex-1 truncate">{room.title}</span>
    </button>
    <div id={`room-views-${room.id}`} hidden={!expanded} className="my-1 ml-3 border-l pl-1">
      {expanded && <RoomViews roomId={room.id} active={active} current={selected} />}
    </div>
  </li>;
}

export function VisualizationLibrary({ children }: { children: (open: boolean) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  return <div className="relative w-12 shrink-0 border-l bg-sidebar max-md:absolute max-md:inset-y-0 max-md:right-0 max-md:w-0 max-md:border-0"
    onPointerEnter={(event) => { if (event.pointerType === "mouse") setOpen(true); }}
    onPointerLeave={(event) => { if (event.pointerType === "mouse") setOpen(false); }}
    onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false); }}
    onKeyDown={(event) => { if (event.key === "Escape") { setOpen(false); trigger.current?.focus(); } }}>
    <Button ref={trigger} variant="ghost" size="icon" className="absolute top-1 right-1 z-40" aria-label="Visualizations" title="Visualizations" aria-expanded={open} aria-controls="visualization-sidebar" onClick={() => setOpen((current) => !current)}><PanelRight /></Button>
    <aside id="visualization-sidebar" aria-label="Visualizations" hidden={!open} className={cn("absolute inset-y-0 right-0 z-30 w-64 max-w-[85vw] flex-col border-l bg-sidebar shadow-lg", open ? "flex" : "hidden")}>
      <div className="flex h-12 shrink-0 items-center gap-2 border-b pl-3 pr-14">
        <h2 className="text-sm font-semibold">Visualizations</h2>
      </div>
      <nav aria-label="Visualizations by chat" className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto p-2">
        {children(open)}
      </nav>
    </aside>
  </div>;
}
