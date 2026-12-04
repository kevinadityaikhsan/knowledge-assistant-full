"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderPlus, Search } from "lucide-react";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { type ChatActions, ChatGroups, FoundChats } from "@/features/chat/chat-navigation";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api, patch, post, remove } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { Chatroom, ChatSection } from "@/lib/types";

/** The reader's chats by section, with the dialogs that organize and delete them. */
export function ChatList() {
  const selectedId = useParams<{ chatroomId?: string[] }>().chatroomId?.[0];
  const router = useRouter();
  const queryClient = useQueryClient();
  const [words, setWords] = useState("");
  const [deleting, setDeleting] = useState<Chatroom | null>(null);
  const [forgetMemories, setForgetMemories] = useState(false);
  const [editingSection, setEditingSection] = useState<ChatSection | null>(null);
  const [sectionName, setSectionName] = useState("");
  const [deletingSection, setDeletingSection] = useState<ChatSection | null>(null);
  const sections = useQuery({ queryKey: queryKeys.chatSections, queryFn: () => api<{ items: ChatSection[] }>("/chat-sections") });
  const selected = useQuery({ queryKey: queryKeys.chatrooms.detail(selectedId ?? ""), queryFn: () => api<Chatroom>(`/chatrooms/${selectedId}`), enabled: !!selectedId }).data;
  const sectionItems = sections.data?.items ?? [];

  const destroy = useMutation({
    mutationFn: (chatroom: Chatroom) => remove(`/chatrooms/${chatroom.id}?forget_memories=${forgetMemories}`),
    onSuccess: async (_, chatroom) => {
      setDeleting(null);
      setForgetMemories(false);
      // Deleting the open chat leaves it, and a chat deleted elsewhere leaves the cache.
      if (chatroom.id === selectedId) router.push("/chat");
      else queryClient.removeQueries({ queryKey: queryKeys.chatrooms.detail(chatroom.id) });
      await Promise.all([queryKeys.chatrooms.lists, queryKeys.me, queryKeys.personalMemories.all]
        .map((queryKey) => queryClient.invalidateQueries({ queryKey })));
    },
    onError: (error) => toast.error(error.message),
  });

  const refreshSections = async () => { await Promise.all([queryClient.invalidateQueries({ queryKey: queryKeys.chatrooms.all }), queryClient.invalidateQueries({ queryKey: queryKeys.chatSections })]); };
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
    onSuccess: async (chatroom) => { queryClient.setQueryData(queryKeys.chatrooms.detail(chatroom.id), chatroom); await queryClient.invalidateQueries({ queryKey: queryKeys.chatrooms.all }); },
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

  return <>
    <div className="mb-1 flex shrink-0 items-center gap-1 rounded-lg border border-transparent pr-1 pl-2.5 transition-colors focus-within:border-ring hover:bg-sidebar-accent focus-within:hover:bg-transparent pointer-coarse:h-11">
      <label className="flex min-w-0 flex-1 items-center gap-2.5 text-muted-foreground focus-within:text-foreground">
        <Search aria-hidden className="size-4 shrink-0" /><span className="sr-only">Search your chats</span>
        <input type="search" value={words} onChange={(event) => setWords(event.target.value)} placeholder="Search chats" maxLength={200}
          className="h-9 min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground pointer-coarse:text-base" />
      </label>
      <Button size="icon-xs" variant="ghost" className="hover:bg-sidebar-accent" aria-label="New section" title="New section" onClick={() => { setSectionName(""); setEditingSection({ id: "", name: "" }); }}><FolderPlus /></Button>
    </div>
    <nav aria-label="Chats" className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto">
      {sections.isLoading && <Skeleton className="m-2 h-12" />}
      {sections.error && <QueryError error={sections.error} retry={() => void sections.refetch()} />}
      {sections.data && words.trim() && <FoundChats words={words.trim()} sections={sectionItems} selectedId={selectedId} actions={actions} />}
      {sections.data && !words.trim() && <ChatGroups sections={sectionItems} selectedId={selectedId} selectedSectionId={selected?.section_id} mode="chats" active actions={actions} />}
    </nav>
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
  </>;
}
