"use client";

import { type InfiniteData, useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { toast } from "sonner";
import type { Message as AgentMessage } from "@ag-ui/core";
import { useAgent, useCopilotKit, useRenderToolCall } from "@copilotkit/react-core/v2";
import { LoaderCircle, RefreshCw, X } from "lucide-react";
import { ChatRuntime, useViewState } from "@/components/chat/chat-runtime";
import { hasVisualContent, NativeVisualization } from "@/components/chat/native-visualization";

import { AnswerMarkdown, CitationList } from "@/components/chat/answer";
import { Composer, VisualizationToggle } from "@/components/chat/composer";
import { DocumentScope } from "@/components/chat/document-scope";
import { useEntityMatcher } from "@/components/chat/entity-links";
import { AssistantAvatar, AssistantMessage, UserBubble } from "@/components/chat/message-item";
import { useMessageHistory } from "@/components/chat/message-history";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { SpaceChips } from "@/components/chat/space-chips";
import { Skeleton } from "@/components/ui/skeleton";
import { api, chatHeaders, patch, runFailure } from "@/lib/api";
import { useSpaceNames } from "@/lib/catalogs";
import { queryKeys } from "@/lib/query-keys";
import type { Chatroom, Citation, MessagePage, ReasoningEffort, SpaceId } from "@/lib/types";
import type { Visualization } from "@/lib/visualizations";

/** Questions typed on the chat start page, sent once their new chat opens. */
export const firstQuestions = new Map<string, { question: string; visualize: boolean }>();

const BUSY = "An answer is still being written in this chat. It appears here once it is saved.";
// An answer continues on the server when its page closes. A recent question without an answer is
// still being answered, so the history is read again until the answer is saved.
const ANSWER_WINDOW_MS = 240_000;
const ANSWER_POLL_MS = 3000;

function runError(event: object): string {
  const { message, code } = event as { message?: unknown; code?: unknown };
  if (code === "THREAD_ALREADY_RUNNING") return BUSY;
  return typeof message === "string" ? message : "The answer failed.";
}

/** Stops the answer being written in a chat, which another page may have started. */
async function stopAnswer(chatroomId: string): Promise<void> {
  const response = await fetch("/api/copilotkit", {
    method: "POST",
    headers: { ...(await chatHeaders()), "Content-Type": "application/json" },
    body: JSON.stringify({ method: "agent/stop", params: { agentId: "default", threadId: chatroomId } }),
  });
  if (!response.ok) throw new Error("The answer could not be stopped. Try again.");
}

interface PendingAnswer {
  question: string;
  status: string;
  compacting: boolean;
  citations: Citation[];
  error: string | null;
  messageId: string | null;
  finished: boolean;
  afterId: string | null;
}

function statusText(event: { step: string; space_ids?: string[]; effort?: ReasoningEffort }, names: Record<string, string>): string {
  if (event.step === "compacting") return "Compacting conversation…";
  if (event.step === "visualizing") return "Preparing the visual explanation…";
  if (event.step === "searching") {
    const label = (event.space_ids ?? []).map((id) => names[id] ?? id).join(", ");
    return `Searching ${label}…`;
  }
  if (event.step === "writing") {
    return event.effort === "low" ? "Writing the answer…" : "Thinking it through…";
  }
  return "Understanding your question…";
}

/** The spaces the chat searches, or the documents it is limited to, which can be changed or lifted. */
function ChatSpaces({ chatroom, children }: { chatroom: Chatroom; children?: React.ReactNode }) {
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (changes: { space_ids?: SpaceId[]; document_ids?: string[] }) => patch<Chatroom>(`/chatrooms/${chatroom.id}`, changes),
    onSuccess: async (room) => { queryClient.setQueryData(queryKeys.chatrooms.detail(room.id), room); await queryClient.invalidateQueries({ queryKey: queryKeys.chatrooms.lists }); },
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
      {children}
    </div>
  );
}

function PendingMessage({ pending, messages }: { pending: PendingAnswer; messages: AgentMessage[] }) {
  const renderToolCall = useRenderToolCall();
  const parts = messages.filter((item) => (!pending.error && item.role === "activity" && hasVisualContent(item.content)) || (item.role === "assistant" && item.content));
  const ready = new Set(parts.filter((item) => item.role === "activity").map((item) => item.id));
  const tools = pending.error ? [] : messages.flatMap((item) => item.role === "assistant" ? item.toolCalls ?? [] : [])
    .filter((call) => call.function.name === "generateSandboxedUi" && !ready.has(`${call.id}-activity`));
  return (
    <div data-answer className="flex gap-3">
      <AssistantAvatar />
      <div className="min-w-0 flex-1 space-y-3 pt-0.5">
        {parts.map((part) => part.role === "activity"
          ? <NativeVisualization key={part.id} activity={part} />
          : part.role === "assistant" && typeof part.content === "string"
            ? <AnswerMarkdown key={part.id} content={part.content} citations={pending.citations} /> : null)}
        {tools.map((call) => <div key={call.id} role="status"><div className="native-tool-loading">{renderToolCall({ toolCall: call })}</div><p className="text-sm text-muted-foreground">{pending.status}</p></div>)}
        {!parts.length && !tools.length && (pending.compacting ? <div role="status" className="flex items-start gap-3 rounded-xl border bg-muted/40 p-3 text-sm"><LoaderCircle aria-hidden className="mt-0.5 size-4 shrink-0 animate-spin text-primary motion-reduce:animate-none" /><div className="grid gap-1"><p className="font-medium">{pending.status}</p><p className="text-xs text-muted-foreground">Keeping recent messages and useful details. Your saved history stays available.</p></div></div> : <p role="status" className="animate-pulse text-sm text-muted-foreground">{pending.status}</p>)}
        <CitationList citations={pending.citations} content={parts.flatMap((part) => part.role === "assistant" && typeof part.content === "string" ? [part.content] : []).join("\n")} reserveSpace={ready.size > 0 || tools.length > 0} />
        {pending.error && <p role="alert" className="text-sm text-destructive">{pending.error}</p>}
      </div>
    </div>
  );
}

export function ChatroomView({ chatroom, navigation }: { chatroom: Chatroom; navigation?: React.ReactNode }) {
  return <ChatRuntime key={chatroom.id}><Conversation chatroom={chatroom} navigation={navigation} /></ChatRuntime>;
}

function Conversation({ chatroom, navigation }: { chatroom: Chatroom; navigation?: React.ReactNode }) {
  const spaceNames = useSpaceNames();
  const queryClient = useQueryClient();
  const requestedView = useSearchParams().get("view");
  const openedView = useRef<string | null>(null);
  const { copilotkit } = useCopilotKit();
  const { agent, isReady } = useAgent({ agentId: `room-${chatroom.id}`, runtimeAgentId: "default", threadId: chatroom.id });
  const controls = useViewState();
  const stopRequested = useRef(false);
  // Set before any await, so a second Enter or click can't start a second answer.
  const sending = useRef(false);
  const [focus, setFocus] = useState<{ messageId: string; activityId: string } | null>(null);
  const messages = useMessageHistory(chatroom.id);
  const [draft, setDraft] = useState("");
  const [visualize, setVisualize] = useState(false);
  const [pending, setPending] = useState<PendingAnswer | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const container = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const layout = useRef({ height: 0, viewport: 0 });
  const lastScroll = useRef(0);
  const bottom = useRef<HTMLDivElement>(null);
  // The view follows new text while the reader is at the bottom, and stays put once they scroll up.
  const following = useRef(true);
  // Sandbox resizing changes scroll position without reader input.
  const readerMoved = useRef(false);
  const viewAnchor = useRef<string | null>(null);
  const readingAnchor = useRef<{ element: HTMLElement; offset: number } | null>(null);
  const rememberPosition = useCallback(() => {
    const view = scroller.current;
    const body = content.current;
    if (!view || !body) return;
    const bounds = view.getBoundingClientRect();
    const items = [...body.querySelectorAll<HTMLElement>("[data-read-anchor]")].filter((element) => element.getBoundingClientRect().height > 0);
    const element = items.find((item) => { const box = item.getBoundingClientRect(); return item.dataset.readAnchor === "text" && box.bottom > bounds.top && box.top < bounds.bottom; })
      ?? items.find((item) => { const top = item.getBoundingClientRect().top; return top >= bounds.top && top < bounds.bottom; })
      ?? items.find((item) => { const box = item.getBoundingClientRect(); return box.bottom > bounds.top && box.top < bounds.bottom; })
      ?? [...body.children].find((item): item is HTMLElement => { const box = item.getBoundingClientRect(); return item instanceof HTMLElement && box.bottom > bounds.top && box.top < bounds.bottom; });
    // Content coordinates separate layout shifts from the reader's scroll movement.
    readingAnchor.current = element ? { element, offset: element.getBoundingClientRect().top - bounds.top + view.scrollTop } : null;
  }, []);
  const readPosition = useCallback(() => {
    if (!readingAnchor.current || scroller.current?.scrollHeight === layout.current.height) rememberPosition();
    readerMoved.current = true;
    viewAnchor.current = null;
    following.current = false;
  }, [rememberPosition]);
  const ordered = useMemo(() => (messages.data?.pages ?? []).flatMap((page) => page.items).reverse(), [messages.data]);
  const superseded = new Set(ordered.filter((message) => message.status === "completed" && message.visualization_id).map((message) => message.visualization_parent_id));
  const [revealed, setRevealed] = useState<Set<string>>(new Set());
  const [jumpTo, setJumpTo] = useState<{ id: string; focus?: boolean } | null>(null);
  const anchor = pending?.afterId ? ordered.findIndex((message) => message.id === pending.afterId) : -1;
  const confirmed = pending?.finished && (pending.messageId
    ? ordered.some((message) => message.id === pending.messageId)
    : (pending.afterId === null || anchor >= 0) && ordered.some((message, index) => index > anchor + 1 && message.role === "assistant"
      && ordered[index - 1]?.role === "user" && ordered[index - 1].content === pending.question
    ));
  const visiblePending = confirmed ? null : pending;
  const latest = ordered.findLast((message) => message.role === "assistant")?.id;
  const last = ordered.at(-1);
  const [now, setNow] = useState(() => Date.now());
  const awaiting = !visiblePending && last?.role === "user" && now - Date.parse(last.created_at) < ANSWER_WINDOW_MS;
  const refreshRecent = messages.refreshRecent;
  useEffect(() => {
    if (!awaiting) return;
    const timer = window.setInterval(() => { setNow(Date.now()); void refreshRecent(); }, ANSWER_POLL_MS);
    return () => window.clearInterval(timer);
  }, [awaiting, refreshRecent]);
  const entities = useEntityMatcher(chatroom.space_ids);
  const fetchNextPage = messages.fetchNextPage;

  useEffect(() => {
    if (!jumpTo) return;
    viewAnchor.current = jumpTo.id;
    const element = scroller.current?.querySelector<HTMLElement>(`#message-${jumpTo.id}`);
    if (element) { element.scrollIntoView({ block: "start" }); if (jumpTo.focus) element.focus({ preventScroll: true }); }
  }, [jumpTo]);

  /** Loads earlier history until the view's message is in it; `active` ends the search early. */
  const openView = useCallback(async (id: string, active: () => boolean) => {
    if (!/^[0-9a-f]{24}$/.test(id)) throw new Error("This view is no longer available.");
    following.current = false;
    readerMoved.current = true;
    let data = queryClient.getQueryData<InfiniteData<MessagePage>>(queryKeys.messages.room(chatroom.id));
    while (active() && data && !data.pages.some((page) => page.items.some((message) => message.id === id)) && data.pages.at(-1)?.has_more) {
      data = (await fetchNextPage({ throwOnError: true })).data;
    }
    if (!active()) return;
    if (!data?.pages.some((page) => page.items.some((message) => message.id === id))) throw new Error("This view is no longer available.");
    setRevealed((current) => new Set(current).add(id));
    setJumpTo({ id, focus: true });
  }, [chatroom.id, fetchNextPage, queryClient]);

  useEffect(() => {
    if (!requestedView) { openedView.current = null; return; }
    if (!messages.isSuccess || openedView.current === requestedView) return;
    openedView.current = requestedView;
    let active = true;
    queueMicrotask(async () => {
      try { await openView(requestedView, () => active); }
      catch (error) { if (active) toast.error(error instanceof Error ? error.message : "The view could not be opened."); }
      if (active) window.history.replaceState(null, "", `/chat/${chatroom.id}`);
    });
    return () => { active = false; };
  }, [requestedView, messages.isSuccess, openView, chatroom.id]);

  function toggleView(id: string) {
    following.current = false;
    viewAnchor.current = null;
    readerMoved.current = true;
    setRevealed((current) => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  }

  useEffect(() => {
    if (following.current) bottom.current?.scrollIntoView({ block: "end" });
  }, [ordered.length, agent.messages]);

  useEffect(() => {
    const view = scroller.current;
    const body = content.current;
    if (!view || !body) return;
    layout.current = { height: view.scrollHeight, viewport: view.clientHeight };
    const observer = new ResizeObserver(() => {
      if (view.scrollTop < lastScroll.current && view.scrollHeight - view.scrollTop - view.clientHeight >= 80) {
        following.current = false;
      }
      layout.current = { height: view.scrollHeight, viewport: view.clientHeight };
      if (viewAnchor.current) {
        view.querySelector<HTMLElement>(`#message-${viewAnchor.current}`)?.scrollIntoView({ block: "start" });
      } else if (following.current) {
        view.scrollTop = view.scrollHeight;
      } else if (readingAnchor.current?.element.isConnected) {
        const anchor = readingAnchor.current;
        const box = anchor.element.getBoundingClientRect();
        if (box.height > 0) {
          const offset = box.top - view.getBoundingClientRect().top + view.scrollTop;
          const shift = offset - anchor.offset;
          anchor.offset = offset;
          if (Math.abs(shift) > 0.5) view.scrollTop += shift;
        }
      }
      lastScroll.current = view.scrollTop;
    });
    observer.observe(body);
    observer.observe(view);
    view.addEventListener("visualization-interaction", readPosition);
    return () => { observer.disconnect(); view.removeEventListener("visualization-interaction", readPosition); };
  }, [readPosition]);

  function loadEarlier() {
    following.current = false;
    viewAnchor.current = null;
    readerMoved.current = true;
    rememberPosition();
    void messages.fetchNextPage();
  }

  async function send(text: string, effort?: ReasoningEffort, visualizationId?: string | null, visualizationRequested = visualize) {
    const question = text.trim();
    if (!question || sending.current || visiblePending || awaiting || !messages.data || !isReady) return;
    sending.current = true;
    try {
      await ask(question, effort, visualizationId, visualizationRequested);
    } finally {
      sending.current = false;
    }
  }

  async function ask(question: string, effort: ReasoningEffort | undefined, visualizationId: string | null | undefined, visualizationRequested: boolean) {
    following.current = true;
    viewAnchor.current = null;
    readerMoved.current = false;
    setDraft("");
    setVisualize(false);
    stopRequested.current = false;
    let answer: PendingAnswer = { question, status: "Understanding your question…", compacting: false, citations: [], error: null, messageId: null, finished: false, afterId: ordered.at(-1)?.id ?? null };
    // The previous turn leaves the runtime before the new answer shows, so it never stands in for it.
    agent.setMessages([{ id: crypto.randomUUID(), role: "user", content: question }]);
    setPending(answer);
    let accepted = false;
    let started = false;
    const target = visualizationId === undefined ? focus?.messageId : visualizationId ?? undefined;
    const subscription = agent.subscribe({
      onEvent: ({ event }) => {
        started = true;
        if (event.type === "CUSTOM") {
          if (event.name === "accepted") accepted = true;
          if (event.name === "status") { const status = event.value as Parameters<typeof statusText>[0]; answer = { ...answer, status: statusText(status, spaceNames), compacting: status.step === "compacting" }; }
          if (event.name === "citations") answer = { ...answer, citations: (event.value as { citations: Citation[] }).citations };
          if (event.name === "done") answer = { ...answer, messageId: (event.value as { message_id: string }).message_id };
        } else if (event.type === "RUN_ERROR") answer = { ...answer, error: runError(event) };
        setPending(answer);
      },
      // HTTP and connection failures end the run before any event arrives.
      onRunFailed: ({ error }) => {
        answer = { ...answer, error: runFailure(error) };
        setPending(answer);
      },
    });
    try {
      // The answer reads a targeted view's saved controls, so its pending changes are saved first.
      if (target) await controls.flush(target);
      await copilotkit.runAgent({ agent, forwardedProps: { reasoning_effort: effort,
        visualization_requested: visualizationRequested,
        visualization_id: visualizationId === undefined ? focus?.messageId : visualizationId,
        visualization_activity_id: visualizationId === undefined ? focus?.activityId : undefined } });
      setFocus(null);
    } catch (error) {
      const message = error instanceof Error ? error.message : "The connection was interrupted.";
      answer = { ...answer, error: message };
    } finally {
      subscription.unsubscribe();
    }
    if (!started && !answer.error && !stopRequested.current) answer = { ...answer, error: "The connection was interrupted. Try again." };
    if (!accepted) { setDraft((current) => current || question); setVisualize(visualizationRequested); }
    if (answer.error) toast.error(answer.error);
    if (answer.messageId && agent.messages.some((item) => item.role === "activity")) {
      const visual = await api<Visualization>(`/messages/${answer.messageId}/visualization`).catch(() => null);
      if (visual) { controls.register(visual); queryClient.setQueryData(queryKeys.visualizations.detail(visual.id), visual); await controls.flush(visual.id).catch(() => undefined); }
    }
    answer = { ...answer, error: stopRequested.current ? "The answer was stopped." : answer.error, finished: true };
    setPending(accepted ? answer : null);
    await Promise.all([queryKeys.chatrooms.all, queryKeys.me, queryKeys.visualizations.room(chatroom.id)].map((queryKey) => queryClient.invalidateQueries({ queryKey })));
    const history = await messages.refreshRecent();
    const savedMessages = history.data?.pages.flatMap((page) => page.items).reverse() ?? [];
    const saved = answer.messageId ? savedMessages.find((message) => message.id === answer.messageId)
      : savedMessages.find((message, index) => message.role === "assistant" && !ordered.some((old) => old.id === message.id)
        && savedMessages[index - 1]?.role === "user" && savedMessages[index - 1].content === question);
    if (accepted && saved?.visualization_id && !readerMoved.current) {
      following.current = false;
      setJumpTo({ id: saved.id });
    }
  }

  function focusView(messageId: string, activityId: string) {
    setFocus({ messageId, activityId });
    container.current?.querySelector<HTMLTextAreaElement>("#question")?.focus();
  }

  function stop() {
    stopRequested.current = true;
    copilotkit.stopAgent({ agent });
  }

  function stopAwaited() {
    stopAnswer(chatroom.id).then(() => refreshRecent(), (error: Error) => toast.error(error.message));
  }

  useEffect(() => {
    const question = firstQuestions.get(chatroom.id);
    if (question === undefined || !messages.data || !isReady) return;
    firstQuestions.delete(chatroom.id);
    // The question leaves the map before it is sent, so it is sent once even if the effect reruns.
    queueMicrotask(() => void send(question.question, undefined, undefined, question.visualize));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- consume once per room; send changes on every render.
  }, [chatroom.id, messages.data, isReady]);

  return (
    <div ref={container} className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-12 shrink-0 items-center gap-1 border-b px-2 max-md:pr-14">
        {navigation}
        <h1 className="min-w-0 flex-1 truncate px-1 text-sm font-medium">{chatroom.title}</h1>
        <Button variant="ghost" size="icon-xs" aria-label="Refresh conversation" title="Refresh conversation" disabled={messages.isFetching} onClick={() => void messages.refetch()}><RefreshCw /></Button>
      </div>

      <div ref={scroller} data-conversation-scroll role="region" aria-label="Conversation" tabIndex={0} className="relative flex-1 overflow-y-auto [overflow-anchor:none]"
        onWheel={readPosition}
        onTouchMove={readPosition}
        onPointerDown={(event) => { if (event.target === event.currentTarget) readPosition(); }}
        onKeyDown={(event) => { if (["PageUp", "PageDown", "Home", "End", " "].includes(event.key)) readPosition(); }}
        onScroll={(event) => {
          const view = event.currentTarget;
          if (viewAnchor.current) { following.current = false; lastScroll.current = view.scrollTop; return; }
          const atEnd = view.scrollHeight - view.scrollTop - view.clientHeight < 80;
          if (atEnd) readerMoved.current = false;
          if (atEnd || view.scrollTop < lastScroll.current || (view.scrollHeight === layout.current.height && view.clientHeight === layout.current.viewport)) {
            following.current = atEnd;
          }
          lastScroll.current = view.scrollTop;
          if (view.scrollHeight === layout.current.height && view.clientHeight === layout.current.viewport) rememberPosition();
        }}>
        <div ref={content} className="mx-auto flex max-w-4xl flex-col gap-6 px-4 py-5 sm:px-6 sm:py-6">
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
                visualCollapsed={superseded.has(message.id) ? !revealed.has(message.id) : undefined} onToggleView={() => toggleView(message.id)}
                question={ordered[index - 1]?.role === "user" ? ordered[index - 1].content : undefined}
                latest={message.id === latest && !visiblePending} onAsk={(question, effort, visualizationId) => void send(question, effort, visualizationId ?? null)} onFocusView={focusView} />
            ),
          )}
          {awaiting && (
            <div role="status" className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              <LoaderCircle aria-hidden className="size-4 shrink-0 animate-spin text-primary motion-reduce:animate-none" />
              <span>Still answering your last question. The answer appears here once it is saved.</span>
            </div>
          )}
          {visiblePending && (
            <>
              <UserBubble content={visiblePending.question} />
              <PendingMessage pending={visiblePending} messages={agent.messages} />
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
        {focus && <div className="mx-auto mb-2 flex max-w-4xl items-center gap-2 text-xs text-muted-foreground"><span>Adjusting the selected view</span><button type="button" aria-label="Clear view focus" onClick={() => setFocus(null)} className="rounded p-1 hover:bg-accent"><X className="size-3.5" /></button></div>}
        <Composer
          className="mx-auto max-w-4xl"
          value={draft}
          onChange={setDraft}
          onSend={() => send(draft)}
          disabled={visiblePending !== null || awaiting || !messages.data || !isReady}
          onStop={visiblePending && !visiblePending.finished ? stop : awaiting ? stopAwaited : undefined}
          placeholder="Ask a follow-up question…"
          footer={
            <div className="flex flex-wrap items-center justify-between gap-2">
              <ChatSpaces chatroom={chatroom}><VisualizationToggle value={visualize} onChange={setVisualize} disabled={visiblePending !== null || awaiting || !messages.data || !isReady} /></ChatSpaces>
              <span className="hidden text-xs text-muted-foreground xl:pointer-fine:inline">Enter to send · Shift+Enter for a new line</span>
            </div>
          }
        />
      </div>
    </div>
  );
}
