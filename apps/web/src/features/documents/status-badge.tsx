import type { LucideIcon } from "lucide-react";
import {
  Archive,
  CircleAlert,
  CircleCheck,
  CirclePause,
  CircleX,
  Clock,
  FileSpreadsheet,
  FileText,
  Hourglass,
  LoaderCircle,
  Presentation,
  Trash2,
} from "lucide-react";

import { SpaceName } from "@/components/catalog-name";
import { Tag } from "@/components/tag";
import { STAGE_LABELS, STATUS_LABELS, formatBytes, formatPageCount } from "@/lib/format";
import type { DocumentStatus, KnowledgeDocument } from "@/lib/types";
import { cn } from "@/lib/utils";

const STATUS_STYLES: Record<DocumentStatus, { icon: LucideIcon; tone: string }> = {
  pending_review: {
    icon: Hourglass,
    tone: "bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-300 dark:ring-amber-400/25",
  },
  queued: {
    icon: Clock,
    tone: "bg-slate-100 text-slate-700 ring-slate-500/20 dark:bg-slate-400/10 dark:text-slate-300 dark:ring-slate-400/25",
  },
  processing: {
    icon: LoaderCircle,
    tone: "bg-sky-50 text-sky-800 ring-sky-600/20 dark:bg-sky-400/10 dark:text-sky-300 dark:ring-sky-400/25",
  },
  indexed: {
    icon: CircleCheck,
    tone: "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-400/10 dark:text-emerald-300 dark:ring-emerald-400/25",
  },
  inactive: {
    icon: CirclePause,
    tone: "bg-violet-50 text-violet-700 ring-violet-600/20 dark:bg-violet-400/10 dark:text-violet-300 dark:ring-violet-400/25",
  },
  failed: {
    icon: CircleAlert,
    tone: "bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-400/10 dark:text-red-300 dark:ring-red-400/25",
  },
  rejected: {
    icon: CircleX,
    tone: "bg-orange-50 text-orange-800 ring-orange-600/20 dark:bg-orange-400/10 dark:text-orange-300 dark:ring-orange-400/25",
  },
  replaced: {
    icon: Archive,
    tone: "bg-slate-50 text-slate-600 ring-slate-500/20 dark:bg-slate-400/10 dark:text-slate-400 dark:ring-slate-400/20",
  },
  deleted: {
    icon: Trash2,
    tone: "bg-slate-50 text-slate-500 ring-slate-500/20 dark:bg-slate-400/10 dark:text-slate-400 dark:ring-slate-400/20",
  },
};

export function StatusBadge({ status, className }: { status: DocumentStatus; className?: string }) {
  const { icon: Icon, tone } = STATUS_STYLES[status];
  return (
    <span
      className={cn(
        "inline-flex h-6 shrink-0 items-center gap-1 rounded-full px-2 text-xs font-medium whitespace-nowrap ring-1 ring-inset",
        tone,
        className,
      )}
    >
      <Icon aria-hidden className={cn("size-3.5", status === "processing" && "animate-spin motion-reduce:animate-none")} />
      {STATUS_LABELS[status]}
    </span>
  );
}

/** Why a document's indexing failed, which also says when indexing waits for an admin to act on it. */
function indexingNotes({ status, processing }: KnowledgeDocument): string[] {
  return processing.error && status === "failed" ? [processing.error] : [];
}

/** State, scope and file properties share one compact metadata band. */
export function DocumentFacts({ document, stateControl }: { document: KnowledgeDocument; stateControl?: React.ReactNode }) {
  const stage = stageText(document);
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t bg-muted/30 px-4 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        {stateControl ?? <StatusBadge status={document.status} />}
        {stage && <span className="text-xs text-muted-foreground">{stage}</span>}
        <Tag className="max-w-52"><SpaceName id={document.space_id} /></Tag>
      </div>
      <dl className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs sm:ml-auto">
        {[
          ["Format", document.source_format.toUpperCase()],
          ["Length", formatPageCount(document)],
          ["Size", formatBytes(document.size_bytes)],
        ].map(([label, value]) => (
          <div key={label} className="flex items-baseline gap-1.5">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="font-medium whitespace-nowrap tabular-nums text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
      {indexingNotes(document).map((note) => (
        <p key={note} className="flex basis-full items-start gap-1.5 text-xs text-foreground">
          <CircleAlert aria-hidden className={cn("mt-px size-3.5 shrink-0",
            document.status === "failed" ? "text-destructive" : "text-amber-700 dark:text-amber-300")} />
          <span className="min-w-0 wrap-anywhere">{note}</span>
        </p>
      ))}
    </div>
  );
}

/** "Extracting entities 3/7" while processing, "#2 in queue" while queued. */
export function stageText(document: KnowledgeDocument): string {
  const { stage, progress, queue_position: position } = document.processing;
  if (document.status === "processing") {
    const label = stage ? STAGE_LABELS[stage] ?? stage : "Starting";
    return progress ? `${label} ${progress.done}/${progress.total}` : label;
  }
  if (document.status === "queued") return position ? `#${position} in queue` : "In queue";
  return "";
}

const FORMAT_ICONS: Record<string, LucideIcon> = {
  xls: FileSpreadsheet,
  xlsx: FileSpreadsheet,
  csv: FileSpreadsheet,
  ppt: Presentation,
  pptx: Presentation,
};

export function FileIcon({ format, className }: { format: string; className?: string }) {
  const Icon = FORMAT_ICONS[format] ?? FileText;
  return (
    <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground", className)}>
      <Icon aria-hidden className="size-4.5" />
    </span>
  );
}
