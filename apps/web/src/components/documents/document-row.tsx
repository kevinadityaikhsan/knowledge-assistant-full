"use client";

import { type QueryClient, useMutation, useQueryClient } from "@tanstack/react-query";
import { Eye, Maximize2, RotateCcw } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { useDocumentViewer } from "@/components/document-viewer";
import { FileIcon, StatusBadge, stageText } from "@/components/documents/status-badge";
import { Tag } from "@/components/tag";
import { Button, buttonVariants } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { post } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { SPACE_NAMES, formatPageCount, formatRelative } from "@/lib/format";
import type { DocumentStatus, KnowledgeDocument } from "@/lib/types";
import { cn } from "@/lib/utils";

const VERBS: Partial<Record<DocumentStatus, string>> = {
  inactive: "deactivated",
  failed: "failed",
  rejected: "rejected",
  replaced: "replaced",
  deleted: "deleted",
};

function documentEvent(document: KnowledgeDocument): string {
  switch (document.status) {
    case "pending_review":
      return `uploaded ${formatRelative(document.uploaded_at)}`;
    case "queued":
    case "processing":
      return stageText(document);
    case "indexed":
      return `indexed ${formatRelative(document.processing.finished_at)}`;
    default:
      return `${VERBS[document.status]} ${formatRelative(document.status_history.at(-1)?.at)}`;
  }
}

export function invalidateDocuments(queryClient: QueryClient) {
  return Promise.all(
    [["documents"], ["document"], ["spaces"], ["graph"], ["facts"], ["entity"], ["paths"],
      ["space-overview"], ["entity-search"], ["fact-search"], ["entity-names"], ["messages"], ["me"]].map((queryKey) =>
      queryClient.invalidateQueries({ queryKey }),
    ),
  );
}

export function ActiveSwitch({ document }: { document: KnowledgeDocument }) {
  const queryClient = useQueryClient();
  const active = document.status === "indexed";
  const toggle = useMutation({
    mutationFn: (on: boolean) => post<KnowledgeDocument>(`/documents/${document.id}/${on ? "activate" : "deactivate"}`),
    onSuccess: async (_, on) => {
      await invalidateDocuments(queryClient);
      toast.success(
        on ? `${document.filename} is active again.` : `${document.filename} is inactive. Answers no longer use it.`,
        { action: { label: "Undo", onClick: () => toggle.mutate(!on) } },
      );
    },
    onError: (error) => {
      toast.error(error.message);
      void invalidateDocuments(queryClient);
    },
  });

  return (
    <label className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
      <Switch
        checked={active}
        disabled={toggle.isPending}
        onCheckedChange={(checked) => toggle.mutate(checked)}
        aria-label={`Use ${document.filename} in answers`}
        className="data-checked:bg-emerald-600"
      />
      <span className="text-foreground">{active ? "Active" : "Inactive"}</span>
    </label>
  );
}

function RetryButton({ document }: { document: KnowledgeDocument }) {
  const queryClient = useQueryClient();
  const retry = useMutation({
    mutationFn: () => post(`/documents/${document.id}/retry`),
    onSuccess: async () => {
      await invalidateDocuments(queryClient);
      toast.success(`${document.filename} is queued again.`);
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <Button size="sm" variant="outline" disabled={retry.isPending} onClick={() => retry.mutate()}>
      <RotateCcw /> Retry
    </Button>
  );
}

function ViewButton({ document }: { document: KnowledgeDocument }) {
  const view = useDocumentViewer();
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button size="icon-sm" variant="ghost" aria-label={`View ${document.filename}`} className="max-sm:hidden"
            onClick={() => view({ documentId: document.id, filename: document.filename })} />
        }
      >
        <Eye />
      </TooltipTrigger>
      <TooltipContent>View PDF</TooltipContent>
    </Tooltip>
  );
}

function PageButton({ document }: { document: KnowledgeDocument }) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Link href={`/document/${document.id}`} aria-label={`Open the page of ${document.filename}`}
            className={buttonVariants({ size: "icon-sm", variant: "ghost", className: "max-sm:hidden" })} />
        }
      >
        <Maximize2 />
      </TooltipTrigger>
      <TooltipContent>Open full page</TooltipContent>
    </Tooltip>
  );
}

function RowActions({ document, onOpen }: { document: KnowledgeDocument; onOpen: () => void }) {
  const me = useMe();
  const admin = me.data?.user.role === "admin";
  const searchable = document.status === "indexed" || document.status === "inactive";
  if (admin && document.status === "pending_review") {
    return <Button size="sm" variant="soft" onClick={onOpen}>Review</Button>;
  }
  if (admin && document.status === "failed") return <RetryButton document={document} />;
  return (
    <>
      {searchable && <ViewButton document={document} />}
      <PageButton document={document} />
    </>
  );
}

interface DocumentRowProps {
  document: KnowledgeDocument;
  onOpen: (id: string) => void;
  showStatus?: boolean;
  showSpace?: boolean;
}

/** The filename and controls lead each row, followed by one aligned metadata line. */
export function DocumentRow({ document, onOpen, showStatus = false, showSpace = true }: DocumentRowProps) {
  const me = useMe();
  const canToggle = me.data?.user.role === "admin" && ["indexed", "inactive"].includes(document.status);
  const event = documentEvent(document);
  const when = event.charAt(0).toUpperCase() + event.slice(1);
  const mobileAction = me.data?.user.role === "admin" && ["pending_review", "failed"].includes(document.status);

  return (
    <li className="@container transition-colors hover:bg-muted/25">
      <div className="grid grid-cols-[2.25rem_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 px-4 py-3">
        <FileIcon format={document.source_format} />
        <button type="button" onClick={() => onOpen(document.id)} title={document.filename}
          className="line-clamp-2 w-full min-w-0 text-left text-sm font-medium wrap-anywhere hover:text-primary hover:underline focus-visible:underline focus-visible:outline-none">
          {document.filename}
        </button>
        <div className={cn("items-center justify-end gap-2",
          canToggle || showStatus || mobileAction ? "flex" : "hidden sm:flex")}>
          {(canToggle || showStatus) && (
            <div data-slot="document-state" className="flex shrink-0 items-center justify-end @xl:w-28">
              {canToggle ? <ActiveSwitch document={document} /> : <StatusBadge status={document.status} />}
            </div>
          )}
          <div data-slot="document-actions" className={cn("items-center justify-end gap-1 sm:flex @xl:w-19 @xl:border-l @xl:pl-2",
            mobileAction ? "flex" : "hidden")}>
            <RowActions document={document} onOpen={() => onOpen(document.id)} />
          </div>
        </div>
        <dl aria-label="Document metadata" className={cn("col-span-3 grid grid-cols-[5.25rem_minmax(0,1fr)] items-center gap-x-3 gap-y-1 text-xs @xl:col-span-2 @xl:col-start-2",
          showSpace ? "@xl:grid-cols-[4.5rem_minmax(0,1fr)_5.25rem_9.5rem]" : "@xl:grid-cols-[4.5rem_minmax(0,1fr)_9.5rem]")}>
          <div className="flex min-h-5 items-center">
            <dt className="sr-only">Length</dt>
            <dd className="whitespace-nowrap text-muted-foreground tabular-nums">{formatPageCount(document.page_count)}</dd>
          </div>
          <div className="flex min-w-0 items-center gap-1">
            <dt className="shrink-0 text-muted-foreground">Uploaded by</dt>
            <dd className="truncate" title={document.uploaded_by.name}>{document.uploaded_by.name}</dd>
          </div>
          {showSpace && <div className="flex min-h-5 items-center justify-center">
            <dt className="sr-only">Department</dt>
            <dd className="flex h-5 items-center justify-center"><Tag>{SPACE_NAMES[document.space_id]}</Tag></dd>
          </div>}
          <div className={cn("flex min-h-5 min-w-0 items-center", !showSpace && "col-start-2 @xl:col-start-auto")}>
            <dt className="sr-only">Latest activity</dt>
            <dd title={when} className="min-w-0 truncate text-muted-foreground">{when}</dd>
          </div>
        </dl>
      </div>
    </li>
  );
}
