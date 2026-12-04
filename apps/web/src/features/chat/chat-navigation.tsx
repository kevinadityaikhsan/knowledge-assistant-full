"use client";

import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, ChevronRight, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { VisualizationChat } from "@/features/chat/visualization-library";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { formatRelative } from "@/lib/format";
import type { Chatroom, ChatroomPage, ChatSection } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

export interface ChatActions {
  deleteChat: (room: Chatroom) => void;
  moveChat: (room: Chatroom, sectionId: string | null) => void;
  renameSection: (section: ChatSection) => void;
  deleteSection: (section: ChatSection) => void;
  reorderSection: (id: string, direction: -1 | 1) => void;
  busy: boolean;
}

function ChatRow({ room, sections, selected, actions }: { room: Chatroom; sections: ChatSection[]; selected: boolean; actions: ChatActions }) {
  return <li className={cn("group relative flex min-w-0 items-center rounded-lg transition-colors hover:bg-sidebar-accent has-aria-expanded:bg-sidebar-accent", selected && "bg-sidebar-accent")}>
    <Link href={`/chat/${room.id}`} aria-current={selected ? "page" : undefined} title={`${room.title}, ${formatRelative(room.last_message_at ?? room.created_at)}`}
      className={cn("min-w-0 flex-1 truncate rounded-lg px-2.5 py-2 text-sm group-focus-within:pr-9 group-hover:pr-9 group-has-aria-expanded:pr-9 pointer-coarse:py-3 pointer-coarse:pr-11", selected && "font-medium text-sidebar-accent-foreground")}>
      {room.title}
    </Link>
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button variant="ghost" size="icon-xs" aria-label={`Chat options ${room.title}`} className="absolute right-1 pointer-fine:opacity-0 pointer-fine:group-focus-within:opacity-100 pointer-fine:group-hover:opacity-100 pointer-fine:aria-expanded:opacity-100" />}><MoreHorizontal /></DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="max-h-80 w-56 overflow-y-auto">
        <DropdownMenuGroup><DropdownMenuLabel>Move to</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={room.section_id ?? "recent"} onValueChange={(value) => actions.moveChat(room, value === "recent" ? null : value)}>
            {sections.map((section) => <DropdownMenuRadioItem key={section.id} value={section.id} disabled={actions.busy}>{section.name}</DropdownMenuRadioItem>)}
            <DropdownMenuRadioItem value="recent" disabled={actions.busy}>Recent</DropdownMenuRadioItem>
          </DropdownMenuRadioGroup>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem variant="destructive" onClick={() => actions.deleteChat(room)}><Trash2 /> Delete chat</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  </li>;
}

/** The newest chats whose title contains the words. */
export function FoundChats({ words, sections, selectedId, actions }: { words: string; sections: ChatSection[]; selectedId?: string; actions: ChatActions }) {
  const found = useQuery({
    queryKey: queryKeys.chatrooms.search(words),
    queryFn: ({ signal }) => api<ChatroomPage>(`/chatrooms?${new URLSearchParams({ limit: "50", q: words })}`, { signal }),
    placeholderData: keepPreviousData,
  });
  if (found.error) return <QueryError error={found.error} retry={() => void found.refetch()} />;
  if (!found.data) return <Skeleton className="m-2 h-12" />;
  return <>
    <p role="status" className={found.data.items.length ? "sr-only" : "px-2.5 py-2 text-sm text-muted-foreground"}>
      {found.data.items.length ? `${found.data.items.length} chats found` : "No chat has these words in its title."}
    </p>
    <ul className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-0.5">
      {found.data.items.map((room) => <ChatRow key={room.id} room={room} sections={sections} selected={room.id === selectedId} actions={actions} />)}
    </ul>
  </>;
}

interface GroupProps {
  sections: ChatSection[];
  selectedId?: string;
  selectedSectionId?: string | null;
  mode: "chats" | "visualizations";
  active: boolean;
  actions?: ChatActions;
}

function SectionGroup({ section, index, ...props }: GroupProps & { section: ChatSection; index: number }) {
  const { sections, mode, active, actions, selectedId, selectedSectionId } = props;
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = !sections.length || (choice ?? (section.id === "recent" || section.id === selectedSectionId));
  const query = useInfiniteQuery({
    queryKey: queryKeys.chatrooms.section(section.id),
    queryFn: ({ pageParam }) => api<ChatroomPage>(`/chatrooms?${new URLSearchParams({ limit: "30", section_id: section.id, ...(pageParam ? { before: pageParam } : {}) })}`),
    initialPageParam: "",
    getNextPageParam: (page) => page.has_more ? page.items.at(-1)?.id : undefined,
    enabled: active && open,
  });
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  const id = `${mode}-section-${section.id}`;
  return <section className="min-w-0">
    {/* Chats that are in no section need no heading of their own until there are sections. */}
    <div className={cn("group flex min-w-0 items-center gap-1", !sections.length && "hidden")}>
      <button type="button" onClick={() => setChoice(!open)} aria-expanded={open} aria-controls={id} className="flex min-w-0 flex-1 items-center gap-1.5 rounded-md px-1.5 py-2 text-left text-xs font-medium text-muted-foreground hover:bg-sidebar-accent focus-visible:outline-2 focus-visible:outline-ring">
        <ChevronRight aria-hidden className={cn("size-3.5 shrink-0 transition-transform motion-reduce:transition-none", open && "rotate-90")} /><span className="truncate">{section.name}</span>
      </button>
      {actions && section.id !== "recent" && <DropdownMenu>
        <DropdownMenuTrigger render={<Button variant="ghost" size="icon-xs" aria-label={`Section options ${section.name}`} className="pointer-fine:opacity-0 pointer-fine:group-hover:opacity-100 pointer-fine:group-focus-within:opacity-100" />}><MoreHorizontal /></DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onClick={() => actions.renameSection(section)}><Pencil /> Rename section</DropdownMenuItem>
          <DropdownMenuItem disabled={actions.busy || index === 0} onClick={() => actions.reorderSection(section.id, -1)}><ArrowUp /> Move up</DropdownMenuItem>
          <DropdownMenuItem disabled={actions.busy || index === sections.length - 1} onClick={() => actions.reorderSection(section.id, 1)}><ArrowDown /> Move down</DropdownMenuItem>
          <DropdownMenuSeparator /><DropdownMenuItem variant="destructive" onClick={() => actions.deleteSection(section)}><Trash2 /> Delete section</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>}
    </div>
    <div id={id} hidden={!open}>
      {query.isLoading && <Skeleton className="m-2 h-12" />}
      {query.error && <QueryError error={query.error} retry={() => void query.refetch()} />}
      {query.isSuccess && !items.length && <p className="px-3 py-2 text-xs text-muted-foreground">{section.id === "recent" ? "New chats appear here." : "Move chats here using their options menu."}</p>}
      <ul className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-0.5">
        {items.map((room) => mode === "visualizations" ? <VisualizationChat key={room.id} room={room} selected={room.id === selectedId} active={active && open} /> : actions ? <ChatRow key={room.id} room={room} sections={sections} selected={room.id === selectedId} actions={actions} /> : null)}
      </ul>
      {query.hasNextPage && <Button variant="ghost" size="sm" className="my-1 w-full" disabled={query.isFetchingNextPage} aria-label={`Load more chats in ${section.name}`} onClick={() => void query.fetchNextPage()}>{query.isFetchingNextPage ? "Loading…" : "Load more chats"}</Button>}
    </div>
  </section>;
}

export function ChatGroups(props: GroupProps) {
  return <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3">
    {[...props.sections, { id: "recent", name: "Recent" }].map((section, index) => <SectionGroup key={section.id} {...props} section={section} index={index} />)}
  </div>;
}
