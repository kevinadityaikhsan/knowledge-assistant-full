"use client";

import { type InfiniteData, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { useAgent, useCopilotKit } from "@copilotkit/react-core/v2";
import { LoaderCircle, RefreshCw, X } from "lucide-react";

import { ChatRuntime, useViewState } from "@/features/chat/chat-runtime";
import { Composer, VisualizationToggle } from "@/features/chat/composer";
import { useEntityMatcher } from "@/features/chat/entity-links";
import { AssistantMessage, UserBubble } from "@/features/chat/message-item";
import { useMessageHistory } from "@/features/chat/message-history";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, runFailure } from "@/lib/api";
import { useSpaceNames } from "@/lib/catalogs";
import { queryKeys } from "@/lib/query-keys";
import type { Chatroom, Citation, MessagePage, ReasoningEffort } from "@/lib/types";
import type { Visualization } from "@/lib/visualizations";
import { takeFirstQuestion, ANSWER_WINDOW_MS, ANSWER_POLL_MS, runError, stopAnswer } from "@/features/chat/answer-runs";
import { PendingAnswer, statusText, PendingMessage } from "@/features/chat/pending-message";
import { ChatSpaces } from "@/features/chat/chat-spaces";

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
  const unanswered = last?.role === "user" && now - Date.parse(last.created_at) < ANSWER_WINDOW_MS;
  const awaiting = !visiblePending && unanswered;
  // A run that ends without its saved answer, such as a stopped one, is saved after its stream ends.
  const polling = unanswered && (!visiblePending || visiblePending.finished);
  const refreshRecent = messages.refreshRecent;
  useEffect(() => {
    if (!polling) return;
    const timer = window.setInterval(() => { setNow(Date.now()); void refreshRecent(); }, ANSWER_POLL_MS);
    return () => window.clearInterval(timer);
  }, [polling, refreshRecent]);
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
    if (!messages.data || !isReady) return;
    // Taken before it is sent, so the question is sent once even if the effect reruns.
    const question = takeFirstQuestion(chatroom.id);
    if (!question) return;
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
