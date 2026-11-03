"use client";

import { ChevronRight } from "lucide-react";
import { useState } from "react";

import { STATUS_LABELS, formatDate, formatDuration, formatUsd } from "@/lib/format";
import type { DocumentStatus, KnowledgeDocument } from "@/lib/types";
import { cn } from "@/lib/utils";

const STAGE_LABELS: Record<string, string> = {
  ocr: "Reading the pages",
  summarize: "Describing it",
  chunk: "Splitting into passages",
  embed: "Embedding passages",
  extract: "Extracting facts",
  merge: "Linking entities",
  write: "Saving to the graph",
  suggest: "Writing its questions",
  compare: "Comparing versions",
  conflicts: "Checking for conflicts",
  finalize: "Finishing",
};

const DOTS: Partial<Record<DocumentStatus, string>> = {
  pending_review: "bg-amber-500",
  processing: "bg-sky-500",
  indexed: "bg-emerald-500",
  inactive: "bg-violet-500",
  failed: "bg-red-500",
  rejected: "bg-orange-500",
};
const HISTORY_SHOWN = 4;

const shortDate = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Jakarta" });
const shortTime = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Jakarta" });
const dayOf = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Jakarta" });

/** How indexing went: its time and cost, opening to each stage of the latest attempt as a bar filled
 * to its share of the longest stage, with the stage's name and time inside, and the cost of a stage
 * that called a model beside it, under the total. */
export function IndexingStages({ document }: { document: KnowledgeDocument }) {
  const { stages } = document.processing;
  if (!stages.length) return null;
  const attempt = Math.max(...stages.map((stage) => stage.attempt));
  const latest = stages.filter((stage) => stage.attempt === attempt);
  const longest = Math.max(...latest.map((stage) => stage.duration_ms), 1);
  const total = document.processing.duration_ms ?? latest.reduce((sum, stage) => sum + stage.duration_ms, 0);
  const cost = latest.reduce((sum, stage) => sum + (stage.cost_usd ?? 0), 0);
  // The totals and the stages share their columns: the bars, then the costs.
  const columns = cost > 0 ? "grid grid-cols-[minmax(0,1fr)_3.75rem] items-center gap-x-3" : "grid grid-cols-[minmax(0,1fr)] items-center";
  return (
    <details className="group">
      <summary className={cn(columns, "cursor-pointer text-sm select-none")}>
        <span className="flex min-w-0 items-center gap-1.5 pr-2">
          <ChevronRight aria-hidden className="size-3.5 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
          <span className="font-medium">Indexing</span>
          {attempt > 1 && <span className="text-muted-foreground">· attempt {attempt}</span>}
          <span className="ml-auto font-medium whitespace-nowrap tabular-nums">{formatDuration(total)}</span>
        </span>
        {cost > 0 && <span className="text-right whitespace-nowrap text-muted-foreground tabular-nums">{formatUsd(cost)}</span>}
      </summary>
      <ol className="mt-2 grid gap-1">
        {latest.map((stage) => (
          <li key={stage.name} className={cn(columns, "text-xs")} title={stage.error ?? undefined}>
            <span className="relative flex h-6 min-w-0 items-center gap-3 overflow-hidden rounded-md bg-muted/70 px-2">
              <span aria-hidden className={cn("absolute inset-y-0 left-0", stage.error ? "bg-destructive/20" : "bg-primary/15 dark:bg-primary/30")}
                style={{ width: `${Math.max(2, (stage.duration_ms / longest) * 100)}%` }} />
              <span className="relative min-w-0 flex-1 truncate">
                {STAGE_LABELS[stage.name] ?? stage.name}
                {stage.error && <span className="font-medium text-destructive"> · failed</span>}
              </span>
              <span className="relative font-medium whitespace-nowrap tabular-nums">{formatDuration(stage.duration_ms)}</span>
            </span>
            {cost > 0 && (
              <span className="text-right whitespace-nowrap text-muted-foreground tabular-nums">
                {stage.cost_usd ? formatUsd(stage.cost_usd) : null}
              </span>
            )}
          </li>
        ))}
      </ol>
    </details>
  );
}

/** The status history, newest first, one line each; the date is repeated only when the day changes. */
export function StatusTimeline({ document }: { document: KnowledgeDocument }) {
  const [all, setAll] = useState(false);
  const entries = [...document.status_history].reverse();
  const shown = all ? entries : entries.slice(0, HISTORY_SHOWN);
  return (
    <div className="grid gap-1.5">
      <ol className="grid gap-1.5">
        {shown.map((entry, index) => {
          const at = new Date(entry.at);
          const sameDay = index > 0 && dayOf.format(new Date(shown[index - 1].at)) === dayOf.format(at);
          return (
            <li key={index} className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-baseline gap-x-2 text-xs">
              <span aria-hidden className={cn("size-2 rounded-full", DOTS[entry.status] ?? "bg-slate-400")} />
              <span className="min-w-0 truncate">
                <span className="font-medium">{STATUS_LABELS[entry.status]}</span>
                <span className="text-muted-foreground"> · {entry.by.user_id ? entry.by.name : "system"}</span>
              </span>
              <time dateTime={entry.at} title={formatDate(entry.at)} className="text-muted-foreground tabular-nums">
                {sameDay ? shortTime.format(at) : shortDate.format(at)}
              </time>
              {entry.note && <p className="col-span-2 col-start-2 line-clamp-2 text-muted-foreground" title={entry.note}>{entry.note}</p>}
            </li>
          );
        })}
      </ol>
      {entries.length > HISTORY_SHOWN && (
        <button type="button" onClick={() => setAll(!all)} className="w-fit text-xs font-medium text-primary hover:underline">
          {all ? "Show less" : `Show all ${entries.length}`}
        </button>
      )}
    </div>
  );
}
