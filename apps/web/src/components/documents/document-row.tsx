"use client";

import { type QueryClient, useMutation, useQueryClient } from "@tanstack/react-query";
import { Eye, Maximize2, RotateCcw } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { useDocumentViewer } from "@/components/document-viewer";
import { FileIcon, StatusBadge, stageText } from "@/components/documents/status-badge";
import { SpaceName } from "@/components/catalog-name";
import { Tag } from "@/components/tag";
import { Button, buttonVariants } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { post } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { formatPageCount, formatRelative } from "@/lib/format";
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
      ["space-overview"], ["entity-search"], ["fact-search"], ["entity-names"], ["messages"], ["visualization"], ["me"]].map((queryKey) =>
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

export function DocumentRow({ document, onOpen, showStatus = false, showSpace = true }: DocumentRowProps) {
  const me = useMe();
  const canToggle = me.data?.user.role === "admin" && ["indexed", "inactive"].includes(document.status);
  const event = documentEvent(document);
  const when = event.charAt(0).toUpperCase() + event.slice(1);
  const mobileAction = me.data?.user.role === "admin" && ["pending_review", "failed"].includes(document.status);

  return (
    <li className="@container transition-colors hover:bg-muted/25">
      <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-3 px-4 py-3 @2xl:grid-cols-[minmax(0,1fr)_10rem_11rem]">
        <div className="col-span-2 flex min-w-0 items-center gap-3 @2xl:col-span-1">
          <FileIcon format={document.source_format} />
          <div className="grid min-w-0 flex-1 gap-1.5">
            <button type="button" onClick={() => onOpen(document.id)} title={document.filename}
              className="line-clamp-2 w-full min-w-0 text-left text-sm font-medium wrap-anywhere hover:text-primary hover:underline focus-visible:underline focus-visible:outline-none">
              {document.filename}
            </button>
            <dl aria-label="File details" className="flex items-center gap-3 text-xs">
              {showSpace && <div className="flex w-20 shrink-0 justify-center">
                <dt className="sr-only">Space</dt>
                <dd className="min-w-0"><Tag className="max-w-full"><SpaceName id={document.space_id} /></Tag></dd>
              </div>}
              <div className={cn("flex items-center", showSpace && "border-l pl-3")}>
                <dt className="sr-only">Length</dt>
                <dd className="whitespace-nowrap text-muted-foreground tabular-nums">{formatPageCount(document.page_count)}</dd>
              </div>
            </dl>
          </div>
        </div>
        <dl aria-label="Document activity" className="grid min-w-0 gap-1 text-xs @2xl:border-l @2xl:pl-4">
          <div className="flex min-w-0 items-baseline gap-1">
            <dt className="shrink-0 text-muted-foreground"><span className="sr-only">Uploaded </span>By</dt>
            <dd className="truncate" title={document.uploaded_by.name}>{document.uploaded_by.name}</dd>
          </div>
          <div className="min-w-0">
            <dt className="sr-only">Latest activity</dt>
            <dd title={when} className="truncate text-muted-foreground">{when}</dd>
          </div>
        </dl>
        <div className={cn("items-center justify-end gap-2",
          canToggle || showStatus || mobileAction ? "flex" : "hidden sm:flex")}>
          {(canToggle || showStatus) && (
            <div data-slot="document-state" className="flex shrink-0 items-center justify-end @2xl:w-24">
              {canToggle ? <ActiveSwitch document={document} /> : <StatusBadge status={document.status} />}
            </div>
          )}
          <div data-slot="document-actions" className={cn("items-center justify-end gap-1 sm:flex @2xl:w-17",
            mobileAction ? "flex" : "hidden")}>
            <RowActions document={document} onOpen={() => onOpen(document.id)} />
          </div>
        </div>
      </div>
    </li>
  );
}
