"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { FileIcon, StatusBadge, stageText } from "@/components/documents/status-badge";
import { SpaceName } from "@/components/catalog-name";
import { Tag } from "@/components/tag";
import { documentsPath } from "@/components/documents/views";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import { api } from "@/lib/api";
import { formatPageCount, formatRelative } from "@/lib/format";
import type { KnowledgeDocument, Page, SpaceId } from "@/lib/types";
import { invalidateKnowledge, queryKeys } from "@/lib/query-keys";

function percent(document: KnowledgeDocument): number | null {
  const progress = document.processing.progress;
  return progress && progress.total ? (progress.done / progress.total) * 100 : null;
}

function ProcessingItem({ document, onOpen }: { document: KnowledgeDocument; onOpen: () => void }) {
  const value = percent(document);
  const processing = document.status === "processing";
  return (
    <li>
      <button type="button" onClick={onOpen}
        className="flex w-full items-center gap-3 rounded-lg px-2 py-2.5 text-left transition-colors hover:bg-muted/60">
        <FileIcon format={document.source_format} />
        <div className="grid min-w-0 flex-1 gap-1">
          <div className="flex items-center justify-between gap-2">
            <span className="truncate text-sm font-medium">{document.filename}</span>
            <StatusBadge status={document.status} />
          </div>
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
            <Tag className="max-w-52"><SpaceName id={document.space_id} /></Tag>
            <span className="font-medium text-foreground">{stageText(document)}</span>
            <span>
              {processing
                ? `started ${formatRelative(document.processing.started_at)}`
                : `queued ${formatRelative(document.processing.queued_at)}`}{" "}
              · {formatPageCount(document.page_count)}
            </span>
          </span>
          {processing && value !== null && <Progress value={value} label={`${document.filename} progress`} barClassName="bg-sky-600 dark:bg-sky-400" />}
        </div>
      </button>
    </li>
  );
}

/** A compact line while documents are queued or processing; opens a dialog with each one. */
export function ProcessingStrip({ space, onOpen }: { space: SpaceId | null; onOpen: (id: string) => void }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const query = useQuery({
    queryKey: queryKeys.documents.list("processing", space),
    queryFn: () =>
      api<Page<KnowledgeDocument>>(documentsPath({ statuses: ["processing", "queued"], space, pageSize: 50 })),
    refetchInterval: (q) => (q.state.data?.total ? 3000 : 15000),
  });
  // A document that leaves the queue changes the lists, counts and graph that show it.
  const queue = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (!query.data) return;
    const current = new Set(query.data.items.map((document) => document.id));
    const left = queue.current && [...queue.current].some((id) => !current.has(id));
    queue.current = current;
    if (left) void invalidateKnowledge(queryClient);
  }, [query.data, queryClient]);
  const items = query.data?.items ?? [];
  // An emptied queue closes its dialog, so the next document doesn't open it again.
  if (open && items.length === 0) setOpen(false);
  if (items.length === 0) return null;

  const current = items.find((document) => document.status === "processing");
  const queued = items.filter((document) => document.status === "queued").length;
  const value = current ? percent(current) : null;

  return (
    <>
      <button type="button" onClick={() => setOpen(true)}
        className="flex w-full items-center gap-3 rounded-xl border border-sky-200 bg-sky-50 px-4 py-2.5 text-left text-sm text-sky-950 transition-colors hover:bg-sky-100/70 dark:border-sky-400/25 dark:bg-sky-400/10 dark:text-sky-100 dark:hover:bg-sky-400/15">
        <LoaderCircle aria-hidden className="size-4 shrink-0 animate-spin text-sky-700 motion-reduce:animate-none dark:text-sky-300" />
        <span className="min-w-0 flex-1 truncate">
          {current ? (
            <>
              Processing <span className="font-medium">{current.filename}</span> · {stageText(current)}
            </>
          ) : (
            `${queued} ${queued === 1 ? "document is" : "documents are"} waiting to be processed`
          )}
        </span>
        {value !== null && <Progress value={value} label="Processing progress" className="hidden w-28 bg-sky-100 sm:block dark:bg-sky-400/20" barClassName="bg-sky-600 dark:bg-sky-400" />}
        {current && queued > 0 && <span className="shrink-0 text-xs font-medium text-sky-800 dark:text-sky-300">+{queued} queued</span>}
        <span className="flex shrink-0 items-center text-xs font-medium text-sky-800 dark:text-sky-300">
          Details <ChevronRight aria-hidden className="size-3.5" />
        </span>
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Processing</DialogTitle>
            <DialogDescription>
              Documents are processed one at a time, in the order they were queued. This list updates by itself.
            </DialogDescription>
          </DialogHeader>
          <ul className="-mx-2 max-h-[60dvh] overflow-y-auto">
            {items.map((document) => (
              <ProcessingItem key={document.id} document={document}
                onOpen={() => {
                  setOpen(false);
                  onOpen(document.id);
                }} />
            ))}
          </ul>
        </DialogContent>
      </Dialog>
    </>
  );
}
