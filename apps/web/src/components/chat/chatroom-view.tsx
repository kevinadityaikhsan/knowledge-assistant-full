"use client";

import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { AnswerMarkdown, CitationList } from "@/components/chat/answer";
import { Composer } from "@/components/chat/composer";
import { DocumentScope } from "@/components/chat/document-scope";
import { useEntityMatcher } from "@/components/chat/entity-links";
import { AssistantAvatar, AssistantMessage, UserBubble } from "@/components/chat/message-item";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { SpaceChips } from "@/components/chat/space-chips";
import { Skeleton } from "@/components/ui/skeleton";
import { api, patch } from "@/lib/api";
import { SPACE_NAMES } from "@/lib/format";
import type { ChatEvent } from "@/lib/sse";
import { streamAnswer } from "@/lib/sse";
import type { Chatroom, Citation, Message, ReasoningEffort, SpaceId } from "@/lib/types";

/** Questions typed on the chat start page, sent once their new chat opens. */
export const firstQuestions = new Map<string, string>();

const PAGE_SIZE = 50;

interface MessagePage {
  items: Message[];
  has_more: boolean;
}

interface PendingAnswer {
  question: string;
  status: string;
  text: string;
  citations: Citation[];
  error: string | null;
  messageId: string | null;
  finished: boolean;
  afterId: string | null;
}

function statusText(event: Extract<ChatEvent, { event: "status" }>["data"]): string {
  if (event.step === "searching") {
    const names = (event.space_ids ?? []).map((id) => SPACE_NAMES[id as SpaceId]).join(", ");
    return `Searching ${names}…`;
  }
  if (event.step === "writing") {
    return event.effort === "low" ? "Writing the answer…" : "Thinking it through…";
  }
  return "Understanding your question…";
}

function applyEvent(answer: PendingAnswer, event: ChatEvent): PendingAnswer {
  switch (event.event) {
    case "status":
      return { ...answer, status: statusText(event.data) };
    case "token":
      return { ...answer, text: answer.text + event.data.text };
    case "citations":
      return { ...answer, citations: event.data.citations };
    case "error":
      return { ...answer, error: event.data.message };
    case "done":
      return { ...answer, messageId: event.data.message_id, finished: true };
    default:
      return answer;
  }
}

/** The spaces the chat searches, or the documents it is limited to, which can be changed or lifted. */
function ChatSpaces({ chatroom }: { chatroom: Chatroom }) {
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (changes: { space_ids?: SpaceId[]; document_ids?: string[] }) => patch<Chatroom>(`/chatrooms/${chatroom.id}`, changes),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["chatrooms"] }),
    onError: (error) => toast.error(error.message),
  });
  const row = useRef<HTMLDivElement>(null);
  return (
    <div ref={row} className="flex min-w-0 flex-wrap items-center gap-2">
      <span className="hidden text-xs text-muted-foreground md:inline">Search in</span>
      {chatroom.documents.length === 0 && (
        <SpaceChips value={chatroom.space_ids} onChange={(spaceIds) => update.mutate({ space_ids: spaceIds })} disabled={update.isPending} />
      )}
      <DocumentScope value={chatroom.documents} anchor={row} disabled={update.isPending}
        onChange={(documents) => update.mutate({ document_ids: documents.map((doc) => doc.id) })} />
    </div>
  );
}

function PendingMessage({ pending }: { pending: PendingAnswer }) {
  return (
    <div className="flex gap-3">
      <AssistantAvatar />
      <div className="min-w-0 flex-1 pt-0.5">
        {pending.text ? (
          <AnswerMarkdown content={pending.text} citations={pending.citations} />
        ) : (
          <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
            <span aria-hidden className="flex gap-1">
              {[0, 150, 300].map((delay) => (
                <span key={delay} className="size-1.5 animate-bounce rounded-full bg-primary/60 motion-reduce:animate-none"
                  style={{ animationDelay: `${delay}ms` }} />
              ))}
            </span>
            {pending.status}
          </p>
        )}
        <CitationList citations={pending.citations} />
        {pending.error && <p className="mt-2 text-sm text-destructive">{pending.error}</p>}
      </div>
    </div>
  );
}

export function ChatroomView({ chatroom }: { chatroom: Chatroom }) {
  const queryClient = useQueryClient();
  // The newest messages first; "Load earlier messages" pages back through the rest.
  const messages = useInfiniteQuery({
    queryKey: ["messages", chatroom.id],
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), ...(pageParam ? { before: pageParam } : {}) });
      return api<MessagePage>(`/chatrooms/${chatroom.id}/messages?${params}`);
    },
    initialPageParam: "",
    getNextPageParam: (page) => (page.has_more ? page.items.at(-1)?.id : undefined),
  });
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState<PendingAnswer | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  // The view follows new text while the reader is at the bottom, and stays put once they scroll up.
  const following = useRef(true);
  // Before earlier messages arrive above, how far the reader was from the bottom, to keep their place.
  const fromBottom = useRef<number | null>(null);
  const ordered = (messages.data?.pages ?? []).flatMap((page) => page.items).reverse();
  const anchor = pending?.afterId ? ordered.findIndex((message) => message.id === pending.afterId) : -1;
  const confirmed = pending?.finished && (pending.messageId
    ? ordered.some((message) => message.id === pending.messageId)
    : (pending.afterId === null || anchor >= 0) && ordered.some((message, index) => index > anchor + 1 && message.role === "assistant"
      && ordered[index - 1]?.role === "user" && ordered[index - 1].content === pending.question
    ));
  const visiblePending = confirmed ? null : pending;
  const latest = ordered.findLast((message) => message.role === "assistant")?.id;
  const entities = useEntityMatcher(chatroom.space_ids);

  useEffect(() => {
    if (following.current) bottom.current?.scrollIntoView({ block: "end" });
  }, [ordered.length, pending?.text]);

  const pages = messages.data?.pages.length;
  useLayoutEffect(() => {
    const view = scroller.current;
    if (view && fromBottom.current !== null) {
      view.scrollTop = view.scrollHeight - fromBottom.current;
      fromBottom.current = null;
    }
  }, [pages]);

  function loadEarlier() {
    const view = scroller.current;
    following.current = false;
    if (view) fromBottom.current = view.scrollHeight - view.scrollTop;
    void messages.fetchNextPage();
  }

  async function send(text: string, effort?: ReasoningEffort) {
    const question = text.trim();
    if (!question || visiblePending || !messages.data) return;
    following.current = true;
    setDraft("");
    let answer: PendingAnswer = { question, status: "Understanding your question…", text: "", citations: [], error: null, messageId: null, finished: false, afterId: ordered.at(-1)?.id ?? null };
    setPending(answer);
    let accepted = false;
    try {
      await streamAnswer(chatroom.id, question, (event) => {
        accepted = true;
        answer = applyEvent(answer, event);
        setPending(answer);
      }, effort);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The question couldn't be sent.");
      // A question turned away before its answer began was never saved, so it goes back in the box,
      // unless something new was typed meanwhile.
      if (!accepted) setDraft((current) => current || question);
      else answer = { ...answer, error: error instanceof Error ? error.message : "The connection was interrupted." };
    }
    answer = { ...answer, finished: true };
    setPending(accepted ? answer : null);
    await Promise.all(
      [["chatrooms"], ["me"]].map((queryKey) => queryClient.invalidateQueries({ queryKey })),
    );
    await messages.refetch();
  }

  useEffect(() => {
    const question = firstQuestions.get(chatroom.id);
    if (question === undefined || !messages.data) return;
    firstQuestions.delete(chatroom.id);
    // The question leaves the map before it is sent, so it is sent once even if the effect reruns.
    queueMicrotask(() => void send(question));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- consume once per room; send changes on every render.
  }, [chatroom.id, messages.data]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* On phones the chat page's bar shows the title. */}
      <div className="hidden min-w-0 border-b px-6 py-2.5 md:block">
        <h1 className="min-w-0 truncate font-medium">{chatroom.title}</h1>
      </div>

      <div ref={scroller} className="relative flex-1 overflow-y-auto"
        onScroll={(event) => {
          const view = event.currentTarget;
          following.current = view.scrollHeight - view.scrollTop - view.clientHeight < 80;
        }}>
        <div className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-5 sm:px-6 sm:py-6">
          {messages.isLoading && <Skeleton className="h-24 w-full" />}
          {messages.error && <QueryError error={messages.error} retry={() => void messages.refetch()} />}
          {messages.hasNextPage && (
            <button type="button" onClick={loadEarlier} disabled={messages.isFetchingNextPage}
              className="mx-auto rounded-full border bg-card px-3 py-1 text-xs font-medium text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground disabled:opacity-60 pointer-coarse:py-2">
              {messages.isFetchingNextPage ? "Loading…" : "Load earlier messages"}
            </button>
          )}
          {messages.isSuccess && ordered.length === 0 && !visiblePending && (
            <p className="py-16 text-center text-sm text-muted-foreground">
              Ask a work question. Answers come only from the documents this chat searches.
            </p>
          )}
          {ordered.map((message, index) =>
            message.role === "user" ? (
              <UserBubble key={message.id} content={message.content} />
            ) : (
              <AssistantMessage key={message.id} message={message} entities={entities}
                question={ordered[index - 1]?.role === "user" ? ordered[index - 1].content : undefined}
                latest={message.id === latest && !visiblePending} onAsk={(question, effort) => void send(question, effort)} />
            ),
          )}
          {visiblePending && (
            <>
              <UserBubble content={visiblePending.question} />
              <PendingMessage pending={visiblePending} />
              {visiblePending.finished && !messages.error && (
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  <span>Waiting for saved history.</span>
                  <Button size="xs" variant="outline" onClick={() => void messages.refetch()}>Reload history</Button>
                </div>
              )}
            </>
          )}
          <div ref={bottom} />
        </div>
      </div>

      <div className="px-3 pt-2 pb-3 sm:px-6 sm:pb-5">
        <Composer
          className="mx-auto max-w-3xl"
          value={draft}
          onChange={setDraft}
          onSend={() => send(draft)}
          disabled={visiblePending !== null || !messages.data}
          placeholder="Ask a follow-up question…"
          footer={
            <div className="flex flex-wrap items-center justify-between gap-2">
              <ChatSpaces chatroom={chatroom} />
              <span className="hidden text-xs text-muted-foreground md:pointer-fine:inline">Enter to send · Shift+Enter for a new line</span>
            </div>
          }
        />
      </div>
    </div>
  );
}
