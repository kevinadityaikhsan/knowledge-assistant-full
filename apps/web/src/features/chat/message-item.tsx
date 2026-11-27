"use client";

import { type InfiniteData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Brain, Copy, CornerDownRight, MessageSquareText, Sparkles, ThumbsDown, ThumbsUp } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { MessageVisualization } from "@/features/chat/visualization";

import { AnswerMarkdown, CitationList } from "@/features/chat/answer";
import type { EntityMatcher } from "@/features/chat/entity-links";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from "@/components/ui/popover";
import { Textarea } from "@/components/ui/textarea";
import { api, post, remove } from "@/lib/api";
import { figureSources, figureText, isFigure, type FigureContent } from "@/lib/figures";
import { citationLocation, formatDuration, formatUsd } from "@/lib/format";
import type { Citation, FeedbackReason, Message, MessagePage, ReasoningEffort } from "@/lib/types";
import { cn } from "@/lib/utils";
import type { Visualization } from "@/lib/visualizations";
import { queryKeys } from "@/lib/query-keys";

const REASONS: { value: FeedbackReason; label: string }[] = [
  { value: "wrong", label: "Wrong or inaccurate" },
  { value: "incomplete", label: "Something is missing" },
  { value: "outdated", label: "Out of date" },
  { value: "off_topic", label: "Didn't answer my question" },
];
const NO_CITATIONS: Citation[] = [];

export function UserBubble({ content }: { content: string }) {
  return (
    <div data-read-anchor="text" className="flex justify-end">
      <div className="max-w-[80%] rounded-2xl rounded-br-md bg-accent px-4 py-2.5 text-[15px] leading-relaxed whitespace-pre-wrap text-foreground">
        {content}
      </div>
    </div>
  );
}

export function AssistantAvatar() {
  return (
    <span aria-hidden className="flex size-7 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary">
      <Sparkles className="size-3.5" />
    </span>
  );
}

/** Answer rating, where thumbs down asks what was wrong for the admins' report. */
function Feedback({ message }: { message: Message }) {
  const queryClient = useQueryClient();
  async function update(feedback: Message["feedback"]) {
    const queryKey = queryKeys.messages.room(message.chatroom_id);
    const fetching = queryClient.getQueryState(queryKey)?.fetchStatus === "fetching";
    await queryClient.cancelQueries({ queryKey });
    queryClient.setQueryData<InfiniteData<MessagePage>>(queryKey,
      (data) => data && ({ ...data, pages: data.pages.map((page) => ({ ...page,
        items: page.items.map((item) => item.id === message.id ? { ...item, feedback } : item),
      })) }),
    );
    if (fetching) await queryClient.refetchQueries({ queryKey, type: "active" });
  }
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<FeedbackReason | null>(message.feedback?.reason ?? null);
  const [comment, setComment] = useState("");
  const rate = useMutation({
    mutationFn: (body: { rating: "up" | "down"; reason?: FeedbackReason | null; comment?: string }) =>
      post<NonNullable<Message["feedback"]>>(`/messages/${message.id}/feedback`, body),
    onSuccess: async (feedback, body) => {
      setOpen(false);
      toast.success(body.rating === "up" ? "Thanks for the feedback." : "Thanks. This helps improve the answers.");
      await update(feedback);
    },
    onError: (error) => toast.error(error.message),
  });
  const clear = useMutation({
    mutationFn: () => remove(`/messages/${message.id}/feedback`),
    onSuccess: async () => {
      setReason(null);
      toast.success("Your rating is removed.");
      await update(null);
    },
    onError: (error) => toast.error(error.message),
  });
  const rating = message.feedback?.rating;
  const busy = rate.isPending || clear.isPending;

  return (
    <div className="flex gap-0.5">
      <Button variant="ghost" size="icon-xs" aria-label={rating === "up" ? "Remove “helpful”" : "Helpful"}
        aria-pressed={rating === "up"} disabled={busy}
        className={cn(rating === "up" && "bg-emerald-50 text-emerald-700 dark:bg-emerald-400/10 dark:text-emerald-400")}
        onClick={() => (rating === "up" ? clear.mutate() : rate.mutate({ rating: "up" }))}>
        <ThumbsUp className={cn(rating === "up" && "fill-current")} />
      </Button>
      {rating === "down" ? (
        <Button variant="ghost" size="icon-xs" aria-label="Remove “not helpful”" aria-pressed disabled={busy}
          className="bg-red-50 text-red-700 dark:bg-red-400/10 dark:text-red-400" onClick={() => clear.mutate()}>
          <ThumbsDown className="fill-current" />
        </Button>
      ) : (
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger render={<Button variant="ghost" size="icon-xs" aria-label="Not helpful" aria-pressed={false} disabled={busy} />}>
          <ThumbsDown />
        </PopoverTrigger>
        <PopoverContent align="start" className="w-72 gap-3">
          <PopoverTitle>What was wrong with this answer?</PopoverTitle>
          <div role="radiogroup" aria-label="Reason" className="flex flex-wrap gap-1.5">
            {REASONS.map((item) => (
              <button key={item.value} type="button" role="radio" aria-checked={reason === item.value}
                onClick={() => setReason(item.value)}
                className={cn("rounded-full border px-2.5 py-1 text-xs transition-colors hover:bg-accent pointer-coarse:py-1.5",
                  reason === item.value && "border-primary/50 bg-primary/10 font-medium text-primary dark:text-indigo-300")}>
                {item.label}
              </button>
            ))}
          </div>
          <Textarea aria-label="Anything to add" placeholder="Anything to add? (optional)" rows={2} maxLength={1000}
            value={comment} onChange={(event) => setComment(event.target.value)} />
          <Button size="sm" className="w-fit" disabled={rate.isPending}
            onClick={() => rate.mutate({ rating: "down", reason, comment: comment.trim() || undefined })}>
            Send feedback
          </Button>
        </PopoverContent>
      </Popover>
      )}
    </div>
  );
}

/** The questions to ask next, in a list opening above its button across the `column` width. */
function AskNext({ suggestions, onAsk, column }: {
  suggestions: string[];
  onAsk: (question: string) => void;
  column: React.RefObject<HTMLElement | null>;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const anchor = useMemo(() => ({
    getBoundingClientRect: () => {
      const across = column.current?.getBoundingClientRect();
      const button = trigger.current?.getBoundingClientRect();
      return across && button ? new DOMRect(across.left, button.top, across.width, button.height) : new DOMRect();
    },
    get contextElement() {
      return trigger.current ?? undefined;
    },
  }), [column]);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger ref={trigger} openOnHover delay={150} render={<Button variant="soft" size="xs" />}>
        <CornerDownRight /> Ask next
      </PopoverTrigger>
      {/* A tray of question cards, set apart from the answer it covers by its own surface. */}
      <PopoverContent anchor={anchor} side="top" align="start"
        className="w-(--anchor-width) gap-1.5 bg-muted p-2">
        <PopoverTitle className="flex items-center gap-1.5 px-1 text-xs font-medium text-muted-foreground">
          <CornerDownRight aria-hidden className="size-3.5" /> Ask next
        </PopoverTitle>
        <ul className="grid gap-1">
          {suggestions.map((suggestion) => (
            <li key={suggestion}>
              <button type="button"
                onClick={() => {
                  setOpen(false);
                  onAsk(suggestion);
                }}
                className="flex w-full items-start gap-2 rounded-lg border bg-card px-3 py-2 text-left text-sm leading-snug shadow-xs transition-colors hover:border-primary/40 hover:bg-accent pointer-coarse:py-2.5">
                <MessageSquareText aria-hidden className="mt-0.5 size-4 shrink-0 text-primary/70" />
                {suggestion}
              </button>
            </li>
          ))}
        </ul>
      </PopoverContent>
    </Popover>
  );
}

/** The answer as plain text with its sources, for pasting elsewhere. */
function plainText(message: Message, visual?: Visualization): string {
  let content = message.visualization_error || message.content;
  if (!content && visual) content = visual.title;
  // A figure's rows go with the answer, so a copied figure-only answer keeps its values.
  const drawn = (visual?.activities ?? []).filter(isFigure).map((item) => figureText(item.content as FigureContent)).filter(Boolean);
  if (drawn.length) content = [content, ...drawn].join("\n\n");
  const sources = (visual?.citations ?? message.citations ?? []).map(
    (citation) => `[${citation.n}] ${citation.filename}, ${citationLocation(citation)}`,
  );
  return sources.length ? `${content}\n\nSources:\n${sources.join("\n")}` : content;
}

export function AssistantMessage({ message, question, latest = false, entities = null, onAsk, onFocusView, earlierVersion, onOpenView, onOpenCanvas, onDrillDown }: {
  message: Message;
  /** The question this message answers. */
  question?: string;
  /** The newest answer, which offers questions to ask next. */
  latest?: boolean;
  entities?: EntityMatcher | null;
  onAsk?: (question: string, effort?: ReasoningEffort, visualizationId?: string) => void;
  onFocusView?: (messageId: string, activityId: string) => void;
  earlierVersion?: boolean;
  onOpenView?: () => void;
  onOpenCanvas?: () => void;
  onDrillDown?: (question: string, messageId: string, activityId: string) => void;
}) {
  const citations = message.citations ?? NO_CITATIONS;
  const effort = message.reasoning_effort;
  const latency = message.latency;
  const cost = message.usage && message.usage.cost_usd > 0 ? message.usage.cost_usd : null;
  const completed = message.status === "completed";
  const suggestions = latest && completed ? (message.suggestions ?? []) : [];
  const hasDetails = effort || latency || cost || message.status === "failed" || message.status === "refused";
  const row = useRef<HTMLDivElement>(null);
  const cache = useQueryClient();
  const visual = completed && !!(message.visualization_id || message.visualization_error);
  // Reads the view that MessageVisualization loads, so a figure's sources, or a source summary's, join the list.
  const drawn = useQuery({
    queryKey: queryKeys.visualizations.detail(message.visualization_id ?? ""),
    queryFn: () => api<Visualization>(`/messages/${message.visualization_id}/visualization`),
    enabled: false,
    select: (data) => data.read_only ? data.citations.map((citation) => citation.n) : figureSources(data.activities),
  }).data;

  async function copy() {
    try {
      const data = message.visualization_id ? await cache.ensureQueryData({
        queryKey: queryKeys.visualizations.detail(message.visualization_id ?? ""),
        queryFn: () => api<Visualization>(`/messages/${message.visualization_id}/visualization`),
      }) : undefined;
      await navigator.clipboard.writeText(plainText(message, data));
      toast.success("The answer is copied.");
    } catch {
      toast.error("The answer couldn't be copied.");
    }
  }

  return (
    <div ref={row} id={`message-${message.id}`} data-answer tabIndex={-1} className="flex scroll-mt-4 gap-3 rounded-lg focus-visible:outline-2 focus-visible:outline-ring">
      <AssistantAvatar />
      <div className="min-w-0 flex-1 pt-0.5">
        {visual ? <MessageVisualization message={message} onFocus={onFocusView} earlier={earlierVersion} onOpen={onOpenView} onOpenCanvas={onOpenCanvas} onDrillDown={onDrillDown} /> : <>
          <AnswerMarkdown content={message.content || "_No answer._"} citations={citations} entities={completed ? entities : null} />
        </>}
        {!earlierVersion && <CitationList citations={citations} content={message.content} drawn={drawn} reserveSpace={!!message.visualization_id} />}
        {!earlierVersion && (completed || hasDetails) && (
          <div data-read-anchor role="group" aria-label="Answer controls and details"
            className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-muted/35 px-1.5 py-1 text-xs text-muted-foreground">
            {completed && (
              <div role="group" aria-label="Answer actions" className="flex flex-wrap items-center gap-0.5">
                <Button variant="ghost" size="icon-xs" aria-label="Copy the answer" title="Copy the answer" onClick={copy}><Copy /></Button>
                {question && onAsk && effort !== "high" && (
                  <Button variant="ghost" size="xs" aria-label="Think harder" title="Ask the same question again, with the most reasoning"
                    onClick={() => onAsk(question, "high")}>
                    <Brain /> <span className="max-sm:sr-only">Think harder</span>
                  </Button>
                )}
                <Feedback message={message} />
                {suggestions.length > 0 && onAsk && <AskNext suggestions={suggestions} onAsk={onAsk} column={row} />}
              </div>
            )}
            {message.status === "failed" && <span className="font-medium text-destructive">Failed</span>}
            {message.status === "refused" && <span className="px-1 py-1 font-medium">Outside the knowledge spaces</span>}
            {(effort || latency || cost) && (
              <div role="group" aria-label="Answer details" className="ml-auto flex flex-wrap items-center justify-end gap-x-2 gap-y-1 px-1 py-1 tabular-nums">
                {effort && <span aria-label={`Reasoning: ${effort}`} title="How much the model reasoned before answering"
                  className="flex items-center gap-1 font-medium capitalize">
                  <Brain aria-hidden className="size-3" /> {effort}
                </span>}
                {latency && <span title="Time to answer" className="whitespace-nowrap">{formatDuration(latency.total_ms)}</span>}
                {cost && <span title="Cost of the answer" className="whitespace-nowrap">{formatUsd(cost)}</span>}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
