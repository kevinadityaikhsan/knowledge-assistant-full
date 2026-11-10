"use client";

import { type UseQueryResult, useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { PanelLeft, Plus, SquarePen, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Logo } from "@/components/brand";
import { ChatroomView, firstQuestions } from "@/components/chat/chatroom-view";
import { Composer } from "@/components/chat/composer";
import { DocumentScope, type ScopeDocument } from "@/components/chat/document-scope";
import { SpaceChips } from "@/components/chat/space-chips";
import { StartPoints } from "@/components/chat/start-points";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Checkbox } from "@/components/ui/checkbox";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Sheet, SheetClose, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { api, post, remove } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { SPACES, formatRelative } from "@/lib/format";
import type { Chatroom, KnowledgeDocument, SpaceId } from "@/lib/types";
import { cn } from "@/lib/utils";

function greeting(): string {
  const hour = new Date().getHours();
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

/** The chosen documents in full, for their questions and summaries. */
function loadedDocuments(results: UseQueryResult<KnowledgeDocument>[]): KnowledgeDocument[] {
  return results.flatMap((result) => (result.data ? [result.data] : []));
}

/** The start page: the first question creates the chat. A link may fill in the question and the
 * space, or limit the chat to one document; the documents can be chosen here too. */
function NewChat({ full, max, onCreate }: {
  full: boolean;
  max: number;
  onCreate: (spaces: SpaceId[], question: string, documentIds: string[]) => Promise<unknown>;
}) {
  const me = useMe();
  const searchParams = useSearchParams();
  const linkedId = searchParams.get("document");
  const [picked, setPicked] = useState<ScopeDocument[] | null>(null);
  const linked = useQuery({
    queryKey: ["document", linkedId],
    queryFn: () => api<KnowledgeDocument>(`/documents/${linkedId}`),
    enabled: linkedId !== null && picked === null,
  });
  // The documents chosen on this page; until a choice, the active document the link names.
  const documents: ScopeDocument[] = picked ?? (linked.data?.status === "indexed" ? [linked.data] : []);
  const needsLinked = linkedId !== null && picked === null;
  const scopeBlocked = needsLinked && (!linked.data || linked.data.status !== "indexed" || linked.isError);
  const scopeError = linked.error ?? (linked.data && linked.data.status !== "indexed" ? new Error("This document is not active. Choose another document or search the selected spaces.") : null);
  const scope = useQueries({
    queries: documents.map((doc) => ({
      queryKey: ["document", doc.id],
      queryFn: () => api<KnowledgeDocument>(`/documents/${doc.id}`),
    })),
    combine: loadedDocuments,
  });
  const [question, setQuestion] = useState(() => searchParams.get("q") ?? "");
  const [spaces, setSpaces] = useState<SpaceId[]>(() => {
    const linked = SPACES.find((space) => space.id === searchParams.get("space"));
    return [linked?.id ?? me.data?.user.department ?? "finance"];
  });
  const [sending, setSending] = useState(false);
  const chips = useRef<HTMLDivElement>(null);
  const firstName = me.data?.user.name.split(" ")[0] ?? "";

  function ask(text: string) {
    if (!text.trim() || full || sending || scopeBlocked) return;
    setSending(true);
    onCreate(spaces, text.trim(), documents.map((doc) => doc.id)).catch(() => setSending(false));
  }

  // The frame of an open chat: the ways in fill the space above the question box at the bottom, and
  // the first question and its answer take their place.
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="relative flex flex-1 flex-col overflow-y-auto">
        <div className="mx-auto my-auto grid w-full max-w-3xl grid-cols-[minmax(0,1fr)] gap-5 px-4 py-6 sm:gap-6 sm:px-6">
          <div className="flex flex-col items-center gap-2 text-center sm:gap-3">
            <Logo className="size-10 rounded-xl [&_svg]:size-5 [@media(max-height:760px)]:hidden" />
            <div className="grid gap-1">
              <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">{greeting()}, {firstName}</h1>
              <p className="text-sm text-balance text-muted-foreground [@media(max-height:760px)]:hidden">
                Ask about policies, procedures or forms. Answers grounded in documents cite their source and page.
              </p>
            </div>
          </div>
          {needsLinked && scopeError && <QueryError error={scopeError} retry={() => void linked.refetch()} />}
          {scopeBlocked && (
            <div className="grid justify-items-center gap-2 text-sm text-muted-foreground">
              {!scopeError && <p role="status">Loading the selected document…</p>}
              <Button variant="outline" size="sm" onClick={() => setPicked([])}>Search the selected spaces instead</Button>
            </div>
          )}
          {!full && !scopeBlocked && <StartPoints spaces={spaces} scope={documents.length ? scope : null} onAsk={ask} />}
        </div>
      </div>
      <div className="px-3 pt-2 pb-3 sm:px-6 sm:pb-5">
        <Composer
          className="mx-auto max-w-3xl"
          value={question}
          onChange={setQuestion}
          autoFocus
          disabled={full || sending || scopeBlocked}
          placeholder={full ? `You have ${max} chats. Delete one to start another.` : "Ask a question…"}
          onSend={() => ask(question)}
          footer={
            <div ref={chips} className="flex min-w-0 flex-wrap items-center gap-2">
              <span className="text-xs text-muted-foreground max-sm:hidden">Search in</span>
              {documents.length === 0 && !needsLinked && <SpaceChips value={spaces} onChange={setSpaces} />}
              <DocumentScope value={documents} onChange={setPicked} anchor={chips} />
            </div>
          }
        />
      </div>
    </div>
  );
}

/** The user's chats with their quota; the sidebar on wide screens, a drawer on phones. */
function ChatList({ items, max, loading, selectedId, onNew, onDelete, onPick, close }: {
  items: Chatroom[];
  max: number;
  loading: boolean;
  selectedId?: string;
  onNew: () => void;
  onDelete: (chatroom: Chatroom) => void;
  onPick?: () => void;
  close?: React.ReactNode;
}) {
  return (
    <>
      <div className="flex items-center justify-between gap-2 px-3 pt-3 pb-2">
        <span className="text-sm font-semibold">
          Chats <span className="ml-0.5 text-xs font-normal text-muted-foreground tabular-nums">{items.length} of {max}</span>
        </span>
        <div className="flex items-center gap-1">
          <Button size="sm" variant="soft" onClick={onNew}>
            <Plus /> New chat
          </Button>
          {close}
        </div>
      </div>
      <nav aria-label="Chats" className="relative flex-1 overflow-y-auto px-2 pb-2">
        {loading && <div className="grid gap-2 p-1">{[0, 1, 2].map((key) => <Skeleton key={key} className="h-10" />)}</div>}
        <ul className="grid gap-0.5">
          {items.map((chatroom) => {
            const current = chatroom.id === selectedId;
            return (
              <li key={chatroom.id}
                className={cn("group flex items-center rounded-lg transition-colors hover:bg-card",
                  current && "bg-card shadow-xs ring-1 ring-border")}>
                <Link href={`/chat/${chatroom.id}`} aria-current={current ? "page" : undefined} onClick={onPick}
                  className="grid min-w-0 flex-1 gap-0.5 px-2.5 py-2">
                  <span className={cn("truncate text-sm", current && "font-medium")}>{chatroom.title}</span>
                  <span className="truncate text-xs text-muted-foreground">
                    {formatRelative(chatroom.last_message_at ?? chatroom.created_at)}
                  </span>
                </Link>
                {/* Shown on hover with a mouse; always shown on touch screens, which have no hover. */}
                <Button variant="ghost" size="icon-xs" aria-label={`Delete ${chatroom.title}`}
                  className="mr-1.5 pointer-fine:opacity-0 pointer-fine:group-focus-within:opacity-100 pointer-fine:group-hover:opacity-100"
                  onClick={() => onDelete(chatroom)}>
                  <Trash2 />
                </Button>
              </li>
            );
          })}
        </ul>
        {!loading && items.length === 0 && (
          <p className="px-2.5 py-3 text-xs text-muted-foreground">Your chats appear here.</p>
        )}
        {items.length >= max && (
          <p className="mx-1 mt-2 rounded-lg bg-amber-50 px-2.5 py-2 text-xs text-amber-900 dark:bg-amber-400/10 dark:text-amber-200">
            You have {max} chats, the limit. Delete one to start another.
          </p>
        )}
      </nav>
    </>
  );
}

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

  const chatrooms = useQuery({
    queryKey: ["chatrooms"],
    queryFn: () => api<{ items: Chatroom[]; max_chatrooms: number }>("/chatrooms"),
  });
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ["chatrooms"] }),
      queryClient.invalidateQueries({ queryKey: ["me"] }),
    ]);

  const create = useMutation({
    mutationFn: ({ spaces, documentIds }: { spaces: SpaceId[]; question: string; documentIds: string[] }) =>
      post<Chatroom>("/chatrooms", documentIds.length ? { document_ids: documentIds } : { space_ids: spaces }),
    onSuccess: async (chatroom, { question }) => {
      firstQuestions.set(chatroom.id, question);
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
      await queryClient.invalidateQueries({ queryKey: ["personal-memories"] });
      await refresh();
      if (chatroom.id === selectedId) router.push("/chat");
    },
    onError: (error) => toast.error(error.message),
  });

  const items = chatrooms.data?.items ?? [];
  const max = chatrooms.data?.max_chatrooms ?? 5;
  const selected = items.find((chatroom) => chatroom.id === selectedId);
  const full = items.length >= max;

  return (
    <>
      <aside className="hidden w-64 shrink-0 flex-col border-r bg-sidebar md:flex">
        <ChatList items={items} max={max} loading={chatrooms.isLoading} selectedId={selectedId}
          onNew={() => router.push("/chat")} onDelete={setDeleting} />
      </aside>
      <Sheet open={listOpen} onOpenChange={setListOpen}>
        <SheetContent side="left" showCloseButton={false} className="w-80 max-w-[85vw] gap-0 bg-sidebar p-0 pt-2">
          <SheetTitle className="sr-only">Chats</SheetTitle>
          <SheetDescription className="sr-only">Open a chat, start a new one, or delete one.</SheetDescription>
          <ChatList items={items} max={max} loading={chatrooms.isLoading} selectedId={selectedId}
            onNew={() => {
              setListOpen(false);
              router.push("/chat");
            }}
            onDelete={setDeleting} onPick={() => setListOpen(false)}
            close={
              <SheetClose render={<Button variant="ghost" size="icon-sm" aria-label="Close" />}>
                <X />
              </SheetClose>
            } />
        </SheetContent>
      </Sheet>

      <section className="flex min-w-0 flex-1 flex-col bg-card">
        {chatrooms.error && <div className="p-4"><QueryError error={chatrooms.error} retry={() => void chatrooms.refetch()} /></div>}
        <div className="flex h-12 shrink-0 items-center gap-1 border-b px-1.5 md:hidden">
          <Button variant="ghost" size="icon" aria-label={`Chats, ${items.length} of ${max}`} onClick={() => setListOpen(true)}>
            <PanelLeft />
          </Button>
          <h1 className="min-w-0 flex-1 truncate text-sm font-medium">{selected?.title ?? "New chat"}</h1>
          {selected && (
            <Button variant="ghost" size="icon" aria-label="New chat" onClick={() => router.push("/chat")}>
              <SquarePen />
            </Button>
          )}
        </div>
        {selected ? (
          <ChatroomView key={selected.id} chatroom={selected} />
        ) : chatrooms.isLoading ? <Skeleton className="m-4 h-24" /> : selectedId && chatrooms.data ? (
          <div className="grid justify-items-center gap-3 p-6 text-sm text-muted-foreground">
            <p>This chat is not available.</p>
            <Button variant="outline" onClick={() => router.push("/chat")}>Start a new chat</Button>
          </div>
        ) : chatrooms.data ? (
          <NewChat key={link} full={full} max={max}
            onCreate={(spaces, question, documentIds) => create.mutateAsync({ spaces, question, documentIds })} />
        ) : null}
      </section>

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => { if (!open) { setDeleting(null); setForgetMemories(false); } }}
        title="Delete this chat?"
        description="It disappears from your list and frees a slot. Saved memories are kept unless you choose to forget them. Chat history remains recorded."
        confirmLabel="Delete"
        pending={destroy.isPending}
        onConfirm={() => deleting && destroy.mutate(deleting)}
      >
        <label className="flex items-start gap-3 text-sm">
          <Checkbox checked={forgetMemories} onCheckedChange={(value) => setForgetMemories(value === true)} />
          <span>Also forget saved memories learned in this chat</span>
        </label>
      </ConfirmDialog>
    </>
  );
}
