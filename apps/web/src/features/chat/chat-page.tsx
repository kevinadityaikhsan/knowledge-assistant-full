"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderPlus, PanelLeft, Plus, SquarePen, X } from "lucide-react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { ChatGroups, type ChatActions } from "@/features/chat/chat-navigation";
import { rememberFirstQuestion } from "@/features/chat/answer-runs";
import { ChatroomView } from "@/features/chat/chatroom-view";
import { VisualizationLibrary } from "@/features/chat/visualization-library";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Sheet, SheetClose, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { api, patch, post, remove } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { Chatroom, ChatSection, SpaceId } from "@/lib/types";
import { cn } from "@/lib/utils";
import { NewChat } from "@/features/chat/new-chat";

export function ChatPage() {
  const { chatroomId } = useParams<{ chatroomId?: string[] }>();
  const selectedId = chatroomId?.[0];
  const router = useRouter();
  const searchParams = useSearchParams();
  // A link that fills in a question, a space or a document starts the page afresh: the page stays
  // mounted while hidden, so its state would otherwise outlive the visit.
  const link = ["q", "space", "document"].map((name) => searchParams.get(name) ?? "").join("|");
  const queryClient = useQueryClient();
  const [deleting, setDeleting] = useState<Chatroom | null>(null);
  const [forgetMemories, setForgetMemories] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);

  const [editingSection, setEditingSection] = useState<ChatSection | null>(null);
  const [sectionName, setSectionName] = useState("");
  const [deletingSection, setDeletingSection] = useState<ChatSection | null>(null);
  const sections = useQuery({ queryKey: queryKeys.chatSections, queryFn: () => api<{ items: ChatSection[] }>("/chat-sections") });
  const room = useQuery({ queryKey: queryKeys.chatrooms.detail(selectedId ?? ""), queryFn: () => api<Chatroom>(`/chatrooms/${selectedId}`), enabled: !!selectedId });
  const refresh = () =>
    Promise.all([queryKeys.chatrooms.all, queryKeys.me].map((queryKey) => queryClient.invalidateQueries({ queryKey })));

  const create = useMutation({
    mutationFn: ({ spaces, documentIds }: { spaces: SpaceId[]; question: string; documentIds: string[]; visualize: boolean }) =>
      post<Chatroom>("/chatrooms", documentIds.length ? { document_ids: documentIds } : { space_ids: spaces }),
    onSuccess: async (chatroom, { question, visualize }) => {
      rememberFirstQuestion(chatroom.id, { question, visualize });
      queryClient.setQueryData(queryKeys.chatrooms.detail(chatroom.id), chatroom);
      await refresh();
      router.push(`/chat/${chatroom.id}`);
    },
    onError: (error) => toast.error(error.message),
  });
  const destroy = useMutation({
    mutationFn: (chatroom: Chatroom) => remove(`/chatrooms/${chatroom.id}?forget_memories=${forgetMemories}`),
    onSuccess: async (_, chatroom) => {
      setDeleting(null);
      setForgetMemories(false);
      // Deleting the open chat leaves it; a deleted chat elsewhere leaves the cache.
      if (chatroom.id === selectedId) router.push("/chat");
      else queryClient.removeQueries({ queryKey: queryKeys.chatrooms.detail(chatroom.id) });
      await Promise.all([queryKeys.chatrooms.lists, queryKeys.me, queryKeys.personalMemories.all]
        .map((queryKey) => queryClient.invalidateQueries({ queryKey })));
    },
    onError: (error) => toast.error(error.message),
  });

  const sectionItems = sections.data?.items ?? [];
  const selected = room.data;
  const refreshSections = async () => { await Promise.all([refresh(), queryClient.invalidateQueries({ queryKey: queryKeys.chatSections })]); };
  const sectionChange = useMutation({
    mutationFn: (change: { id?: string; name: string }) => change.id ? patch<ChatSection>(`/chat-sections/${change.id}`, { name: change.name }) : post<ChatSection>("/chat-sections", { name: change.name }),
    onSuccess: async () => { setEditingSection(null); await refreshSections(); },
    onError: (error) => toast.error(error.message),
  });
  const sectionDelete = useMutation({
    mutationFn: (section: ChatSection) => remove(`/chat-sections/${section.id}`),
    onSuccess: async () => { setDeletingSection(null); await refreshSections(); },
    onError: (error) => toast.error(error.message),
  });
  const move = useMutation({
    mutationFn: ({ chatroom, sectionId }: { chatroom: Chatroom; sectionId: string | null }) => patch<Chatroom>(`/chatrooms/${chatroom.id}`, { section_id: sectionId }),
    onSuccess: async (chatroom) => { queryClient.setQueryData(queryKeys.chatrooms.detail(chatroom.id), chatroom); await refresh(); },
    onError: async (error) => { toast.error(error.message); await refreshSections(); },
  });
  const reorder = useMutation({
    mutationFn: (ids: string[]) => api<{ items: ChatSection[] }>("/chat-sections/order", { method: "PUT", body: JSON.stringify({ ids }) }),
    onSuccess: (value) => { queryClient.setQueryData(queryKeys.chatSections, value); },
    onError: async (error) => { toast.error(error.message); await refreshSections(); },
  });
  const actions: ChatActions = {
    busy: move.isPending || reorder.isPending,
    deleteChat: setDeleting,
    moveChat: (chatroom, sectionId) => { if ((chatroom.section_id ?? null) !== sectionId) move.mutate({ chatroom, sectionId }); },
    renameSection: (section) => { setSectionName(section.name); setEditingSection(section); },
    deleteSection: setDeletingSection,
    reorderSection: (id, direction) => {
      const ids = sectionItems.map((section) => section.id);
      const index = ids.indexOf(id);
      [ids[index], ids[index + direction]] = [ids[index + direction], ids[index]];
      reorder.mutate(ids);
    },
  };
  function chatList(onPick?: () => void, close?: React.ReactNode) {
    return <>
      <div className="flex h-12 shrink-0 items-center justify-between gap-1 px-3">
        <span className="text-sm font-semibold">Chats</span>
        <div className="flex items-center gap-1">
          <Button size="icon-sm" variant="ghost" aria-label="New section" title="New section" onClick={() => { setSectionName(""); setEditingSection({ id: "", name: "" }); }}><FolderPlus /></Button>
          <Button size="sm" variant="soft" onClick={() => { onPick?.(); router.push("/chat"); }}><Plus /> New chat</Button>{close}
        </div>
      </div>
      <nav aria-label="Chats" className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto px-2 pb-2">
        {sections.isLoading && <Skeleton className="m-2 h-12" />}
        {sections.error && <QueryError error={sections.error} retry={() => void sections.refetch()} />}
        {sections.data && <ChatGroups sections={sectionItems} selectedId={selectedId} selectedSectionId={selected?.section_id} mode="chats" idPrefix={onPick ? "mobile-chats" : "chats"} active actions={actions} onPick={onPick} />}
      </nav>
    </>;
  }
  const navigation = <>
    <Button variant="ghost" size="icon" className="hidden md:inline-flex" aria-label={sidebarOpen ? "Hide chats" : "Show chats"} aria-expanded={sidebarOpen} aria-controls="chat-list" onClick={() => setSidebarOpen((open) => !open)}><PanelLeft /></Button>
    <Button variant="ghost" size="icon" className="md:hidden" aria-label="Chats" aria-expanded={listOpen} onClick={() => setListOpen(true)}><PanelLeft /></Button>
  </>;

  return (
    <div className="relative flex min-h-0 min-w-0 flex-1">
      <aside id="chat-list" aria-label="Chat list" className={cn("hidden w-64 shrink-0 flex-col border-r bg-sidebar", sidebarOpen && "md:flex")}>
        {chatList()}
      </aside>
      <Sheet open={listOpen} onOpenChange={setListOpen}>
        <SheetContent side="left" showCloseButton={false} className="w-80 max-w-[85vw] gap-0 bg-sidebar p-0 pt-2">
          <SheetTitle className="sr-only">Chats</SheetTitle>
          <SheetDescription className="sr-only">Open a chat, start a new one, or delete one.</SheetDescription>
          {chatList(() => setListOpen(false), <SheetClose render={<Button variant="ghost" size="icon-sm" aria-label="Close" />}><X /></SheetClose>)}
        </SheetContent>
      </Sheet>

      <section className="flex min-w-0 flex-1 flex-col bg-card">
        {room.error && <div className="p-4"><QueryError error={room.error} retry={() => void room.refetch()} /></div>}
        {!selected && <div className="flex h-12 shrink-0 items-center gap-1 border-b px-2 max-md:pr-14">{navigation}<h1 className="truncate text-sm font-medium">{selectedId ? "Chat" : "New chat"}</h1></div>}
        {selected ? (
          <ChatroomView key={selected.id} chatroom={selected} navigation={<>{navigation}<Button variant="ghost" size="icon" aria-label="New chat" title="New chat" onClick={() => router.push("/chat")}><SquarePen /></Button></>} />
        ) : room.isLoading && !!selectedId ? <Skeleton className="m-4 h-24" /> : selectedId ? !room.error && (
          <div className="grid justify-items-center gap-3 p-6 text-sm text-muted-foreground">
            <p>This chat is not available.</p>
            <Button variant="outline" onClick={() => router.push("/chat")}>Start a new chat</Button>
          </div>
        ) : (
          <NewChat key={link}
            onCreate={(spaces, question, documentIds, visualize) => create.mutateAsync({ spaces, question, documentIds, visualize })} />
        )}
      </section>
      <VisualizationLibrary key={selectedId ?? "new-chat"}>{(open) => <>
        {sections.error && <QueryError error={sections.error} retry={() => void sections.refetch()} />}
        <ChatGroups sections={sectionItems} selectedId={selectedId} selectedSectionId={selected?.section_id} mode="visualizations" active={open} />
      </>}</VisualizationLibrary>
      <Dialog open={editingSection !== null} onOpenChange={(open) => { if (!open) setEditingSection(null); }}>
        <DialogContent>
          <form className="grid gap-4" onSubmit={(event) => { event.preventDefault(); if (sectionName.trim()) sectionChange.mutate({ id: editingSection?.id || undefined, name: sectionName.trim() }); }}>
            <DialogHeader><DialogTitle>{editingSection?.id ? "Rename section" : "New section"}</DialogTitle><DialogDescription>Organize your chats. New chats start in Recent.</DialogDescription></DialogHeader>
            <label className="grid gap-2 text-sm">Section name<Input autoFocus value={sectionName} onChange={(event) => setSectionName(event.target.value)} maxLength={64} required /></label>
            <DialogFooter><Button type="button" variant="ghost" onClick={() => setEditingSection(null)}>Cancel</Button><Button type="submit" disabled={!sectionName.trim() || sectionChange.isPending}>Save</Button></DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
      <ConfirmDialog open={deletingSection !== null} onOpenChange={(open) => { if (!open) setDeletingSection(null); }} title="Delete this section?" description="Its chats move to Recent. Chat history and saved memories are kept." confirmLabel="Delete section" pending={sectionDelete.isPending} onConfirm={() => deletingSection && sectionDelete.mutate(deletingSection)} />

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => { if (!open) { setDeleting(null); setForgetMemories(false); } }}
        title="Delete this chat?"
        description="It disappears from your list. Saved memories are kept unless you choose to forget them. Chat history remains recorded."
        confirmLabel="Delete"
        pending={destroy.isPending}
        onConfirm={() => deleting && destroy.mutate(deleting)}
      >
        <label className="flex items-start gap-3 text-sm">
          <Checkbox checked={forgetMemories} onCheckedChange={(value) => setForgetMemories(value === true)} />
          <span>Also forget saved memories learned in this chat</span>
        </label>
      </ConfirmDialog>
    </div>
  );
}
