"use client";

import { ChevronRight } from "lucide-react";

import { STAGE_LABELS, STATUS_LABELS, formatDate, formatDuration, formatUsd } from "@/lib/format";
import type { DocumentStatus, KnowledgeDocument, Stage } from "@/lib/types";
import { Tag } from "@/components/tag";
import { cn } from "@/lib/utils";

const DOTS: Partial<Record<DocumentStatus, string>> = {
  pending_review: "bg-amber-500",
  processing: "bg-sky-500",
  indexed: "bg-emerald-500",
  inactive: "bg-violet-500",
  failed: "bg-red-500",
  rejected: "bg-orange-500",
};

/** Show the latest attempt, with duration bars normalized to its longest displayed stage. */
export function IndexingStages({ document }: { document: KnowledgeDocument }) {
  const { stages } = document.processing;
  if (!stages.length) return null;
  const attempt = Math.max(...stages.map((stage) => stage.attempt));
  const latest = stages.filter((stage) => stage.attempt === attempt);
  // A step tried again later is one row, showing how its last try went and what all of them cost.
  const steps = new Map<string, Stage>();
  for (const stage of latest) {
    steps.set(stage.name, { ...stage, cost_usd: (steps.get(stage.name)?.cost_usd ?? 0) + (stage.cost_usd ?? 0) });
  }
  const visible = [...steps.values()].filter((stage) => !["chunk", "lineage", "finalize"].includes(stage.name) || stage.error);
  const longest = Math.max(...visible.map((stage) => stage.duration_ms), 1);
  const total = document.processing.duration_ms ?? latest.reduce((sum, stage) => sum + stage.duration_ms, 0);
  const cost = latest.reduce((sum, stage) => sum + (stage.cost_usd ?? 0), 0);
  const columns = cn("grid items-baseline gap-x-2", cost > 0
    ? "grid-cols-[minmax(0,1fr)_4.5rem_4.5rem]" : "grid-cols-[minmax(0,1fr)_4.5rem]");
  const stageColumns = cn("grid items-baseline gap-x-3", cost > 0
    ? "grid-cols-[minmax(0,1fr)_5.5rem] @md:grid-cols-[minmax(0,1fr)_4.5rem_4.5rem]"
    : "grid-cols-[minmax(0,1fr)_4.5rem]");
  return (
    <details className="group @container">
      <summary className={cn(columns, "cursor-pointer text-sm select-none")}>
        <span className="flex min-w-0 flex-wrap items-center gap-1.5">
          <ChevronRight aria-hidden className="size-3.5 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
          <span className="font-medium">Indexing</span>
          {attempt > 1 && <Tag>Attempt {attempt}</Tag>}
        </span>
        <span className="text-right font-medium whitespace-nowrap tabular-nums">{formatDuration(total, 0)}</span>
        {cost > 0 && <span className="text-right whitespace-nowrap text-muted-foreground tabular-nums">{formatUsd(cost, 4)}</span>}
      </summary>
      <div className="mt-3 overflow-hidden rounded-lg border">
        <ol aria-label="Indexing stages" className="divide-y">
          {visible.map((stage) => (
            <li key={stage.name} className={cn(stageColumns, "px-3 py-2.5 text-xs")}>
              <div className={cn("min-w-0", cost > 0 && "row-span-2 @md:row-span-1")}>
                <span className="block leading-relaxed wrap-anywhere">
                  {STAGE_LABELS[stage.name] ?? stage.name}
                  {stage.error && <Tag className="ml-2 bg-destructive/10 text-destructive">Failed</Tag>}
                </span>
                <span aria-hidden className="mt-1.5 block h-1.5 overflow-hidden rounded-full bg-muted">
                  <span className={cn("block h-full rounded-full", stage.error ? "bg-destructive/60" : "bg-primary/50")}
                    style={{ width: `${Math.max(2, (stage.duration_ms / longest) * 100)}%` }} />
                </span>
              </div>
              <span aria-label={`Duration: ${formatDuration(stage.duration_ms, 0)}`} className="text-right font-medium whitespace-nowrap tabular-nums">{formatDuration(stage.duration_ms, 0)}</span>
              {cost > 0 && <span className="col-start-2 text-right whitespace-nowrap text-muted-foreground tabular-nums @md:col-start-3 @md:row-start-1"
                title={stage.cost_usd ? undefined : "No model cost recorded"}>
                {stage.cost_usd ? formatUsd(stage.cost_usd, 4) : "–"}
              </span>}
              {stage.refused.map((reason, index) => (
                <p key={index} className="col-span-full mt-1.5 leading-relaxed text-muted-foreground wrap-anywhere">Asked again: {reason}</p>
              ))}
              {stage.error && <p className="col-span-full mt-1.5 leading-relaxed text-muted-foreground wrap-anywhere">{stage.error}</p>}
            </li>
          ))}
        </ol>
      </div>
    </details>
  );
}

/** Status changes with their actor, timestamp and note, newest first. */
export function StatusTimeline({ document }: { document: KnowledgeDocument }) {
  const entries = [...document.status_history].reverse();
  return (
    <div className="@container">
      <ol className="divide-y">
        {entries.map((entry, index) => (
          <li key={index} className="grid items-baseline gap-x-3 gap-y-1 py-2.5 @md:grid-cols-[7rem_minmax(0,1fr)_auto]">
            <div className="grid min-w-0 grid-cols-[7rem_minmax(0,1fr)] items-baseline gap-x-3 gap-y-1 @md:contents">
              <span className="flex items-center gap-2 text-xs font-medium">
                <span aria-hidden className={cn("size-2 shrink-0 rounded-full", DOTS[entry.status] ?? "bg-slate-400")} />
                {STATUS_LABELS[entry.status]}
              </span>
              <span className="min-w-0 text-xs text-muted-foreground wrap-anywhere">
                <span className="sr-only">Changed by </span>{entry.by.user_id ? entry.by.name : "System"}
              </span>
            </div>
            <time dateTime={entry.at} className="pl-4 text-xs text-muted-foreground tabular-nums @md:pl-0 @md:text-right">{formatDate(entry.at)}</time>
            {entry.note && <p className="col-span-full pl-4 text-xs leading-relaxed text-muted-foreground wrap-anywhere">{entry.note}</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}
