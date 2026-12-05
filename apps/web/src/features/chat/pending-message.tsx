"use client";

import type { Message as AgentMessage } from "@ag-ui/core";
import { useRenderToolCall } from "@copilotkit/react-core/v2";
import { LoaderCircle } from "lucide-react";

import { VisualCard } from "@/features/chat/visual-card";
import { hasVisualContent, NativeVisualization } from "@/features/chat/native-visualization";
import { figureSources, isFigure } from "@/lib/figures";
import { AnswerMarkdown, CitationList } from "@/features/chat/answer";
import { CitationNumbers, useNumbering } from "@/lib/citation-numbers";
import type { Citation, ReasoningEffort } from "@/lib/types";

export interface PendingAnswer {
  question: string;
  status: string;
  compacting: boolean;
  citations: Citation[];
  error: string | null;
  messageId: string | null;
  finished: boolean;
  // When the run ended, from which its saved answer is awaited for ANSWER_WINDOW_MS.
  finishedAt: number | null;
  /** The saved question from the run's accepted event, which its saved answer names. */
  userMessageId: string | null;
}

export function statusText(event: { step: string; space_ids?: string[]; effort?: ReasoningEffort }, names: Record<string, string>): string {
  if (event.step === "compacting") return "Compacting conversation…";
  if (event.step === "querying") return "Querying spreadsheet tables…";
  if (event.step === "visualizing") return "Preparing the visual…";
  if (event.step === "searching") {
    const label = (event.space_ids ?? []).map((id) => names[id] ?? id).join(", ");
    return `Searching ${label}…`;
  }
  if (event.step === "writing") {
    return event.effort === "low" ? "Writing the answer…" : "Thinking it through…";
  }
  return "Understanding your question…";
}

export function PendingMessage({ pending, messages }: { pending: PendingAnswer; messages: AgentMessage[] }) {
  const renderToolCall = useRenderToolCall();
  const parts = messages.filter((item) => (!pending.error && item.role === "activity" && (isFigure(item) || hasVisualContent(item.content))) || (item.role === "assistant" && item.content));
  const ready = new Set(parts.filter((item) => item.role === "activity").map((item) => item.id));
  const written = parts.flatMap((part) => part.role === "assistant" && typeof part.content === "string" ? [part.content] : []);
  const numbers = useNumbering(pending.citations.map((citation) => citation.n), written);
  const tools = pending.error ? [] : messages.flatMap((item) => item.role === "assistant" ? item.toolCalls ?? [] : [])
    .filter((call) => call.function.name === "generateSandboxedUi" && !ready.has(`${call.id}-activity`));
  return (
    <CitationNumbers value={numbers}><div data-answer className="min-w-0 space-y-3">
      {parts.map((part) => part.role === "activity"
        ? isFigure(part) ? <VisualCard key={part.id} activity={part} /> : <NativeVisualization key={part.id} activity={part} />
        : part.role === "assistant" && typeof part.content === "string"
          ? <AnswerMarkdown key={part.id} content={part.content} citations={pending.citations} /> : null)}
      {tools.map((call) => <div key={call.id} role="status"><div className="native-tool-loading">{renderToolCall({ toolCall: call })}</div><p className="text-sm text-muted-foreground">{pending.status}</p></div>)}
      {!parts.length && !tools.length && (pending.compacting ? <div role="status" className="flex items-start gap-3 rounded-xl border bg-muted/40 p-3 text-sm"><LoaderCircle aria-hidden className="mt-0.5 size-4 shrink-0 animate-spin text-primary motion-reduce:animate-none" /><div className="grid gap-1"><p className="font-medium">{pending.status}</p><p className="text-xs text-muted-foreground">Keeping recent messages and useful details. Your saved history stays available.</p></div></div> : <p role="status" className="flex items-center gap-2.5 text-muted-foreground"><LoaderCircle aria-hidden className="size-4 shrink-0 animate-spin text-primary motion-reduce:animate-none" />{pending.status}</p>)}
      <CitationList citations={pending.citations} content={written.join("\n")} drawn={figureSources(parts.filter((part) => part.role === "activity"))} reserveSpace={ready.size > 0 || tools.length > 0} />
      {pending.error && <p role="alert" className="text-sm text-destructive">{pending.error}</p>}
    </div></CitationNumbers>
  );
}
