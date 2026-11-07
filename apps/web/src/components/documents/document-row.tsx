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

export function ActiveSwitch({ document, withLabel = false }: { document: KnowledgeDocument; withLabel?: boolean }) {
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
      {/* The status badge beside it names the state; the label names what the switch does. */}
      {withLabel && <span className="text-foreground">Use in answers</span>}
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

/** Phones keep the switch alone in the row; the document's dialog, a tap on its name, has the rest. */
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
      {searchable && admin && <ActiveSwitch document={document} />}
    </>
  );
}

interface DocumentRowProps {
  document: KnowledgeDocument;
  onOpen: (id: string) => void;
  showStatus?: boolean;
  showSpace?: boolean;
}

/** A document in a list: its name first, the space and its latest event in columns that line up
 * from row to row on wide screens, and the smaller facts under the name. */
export function DocumentRow({ document, onOpen, showStatus = false, showSpace = true }: DocumentRowProps) {
  const event = documentEvent(document);
  const when = event.charAt(0).toUpperCase() + event.slice(1);
  const space = showSpace && <Tag>{SPACE_NAMES[document.space_id]}</Tag>;

  return (
    <li className="group flex items-center gap-3 px-4 py-2.5 transition-colors hover:bg-muted/50">
      <FileIcon format={document.source_format} />
      <div className="grid min-w-0 flex-1 gap-0.5">
        <button type="button" onClick={() => onOpen(document.id)} title={document.filename}
          className="block max-w-full truncate text-left text-sm font-medium hover:text-primary hover:underline focus-visible:underline focus-visible:outline-none">
          {document.filename}
        </button>
        <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-muted-foreground md:hidden">
          {space}
          <span>{when}</span>
        </p>
        <p className="truncate text-xs text-muted-foreground">
          {formatPageCount(document.page_count)} · uploaded by {document.uploaded_by.name}
        </p>
      </div>
      {showSpace && <span className="w-22 shrink-0 max-md:hidden">{space}</span>}
      <span className="w-40 shrink-0 text-xs text-muted-foreground max-md:hidden">{when}</span>
      {showStatus && <StatusBadge status={document.status} />}
      <div className="flex shrink-0 items-center gap-2">
        <RowActions document={document} onOpen={() => onOpen(document.id)} />
      </div>
    </li>
  );
}
