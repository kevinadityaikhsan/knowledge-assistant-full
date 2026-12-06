"use client";

import { ChevronRight, Eye, Maximize2, MessageSquare, Network, RotateCcw } from "lucide-react";
import Link from "next/link";

import { useDocumentViewer } from "@/components/document-viewer";
import { ActiveSwitch } from "@/features/documents/document-row";
import { IndexingStages, StatusTimeline } from "@/features/documents/indexing-record";
import { OriginalFile } from "@/features/documents/original-file";
import { useDocument } from "@/lib/documents";
import { DocumentFacts, FileIcon } from "@/features/documents/status-badge";
import { QueryError } from "@/components/query-error";
import { Tag } from "@/components/tag";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { post } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { STATUS_LABELS, formatDate, isSpreadsheet } from "@/lib/format";
import type { DocumentStatus, KnowledgeDocument } from "@/lib/types";
import { KnowledgeField, UsageField, DocumentActivity } from "@/features/documents/document-fields";
import { useDocumentAction, ReviewActions, DeleteAction } from "@/features/documents/document-actions";
import { exploreHref } from "@/features/graph/routes";

const WITH_PDF: DocumentStatus[] = ["pending_review", "queued", "processing", "indexed", "inactive", "failed"];

const DELETABLE: DocumentStatus[] = ["pending_review", "queued", "indexed", "inactive", "failed"];

function DocumentBody({ document, onClose }: { document: KnowledgeDocument; onClose: () => void }) {
  const me = useMe();
  const view = useDocumentViewer();
  const run = useDocumentAction();
  const admin = me.data?.user.role === "admin";
  const own = document.uploaded_by.user_id === me.data?.user.id;
  const usage = document.usage;
  const { processing } = document;

  return (
    <>
      <DialogHeader className="gap-0 overflow-hidden rounded-xl border bg-card">
        <div className="flex items-start gap-3 p-4 pr-10">
          <FileIcon format={document.source_format} className="size-10" />
          <DialogTitle className="min-w-0 wrap-anywhere">
            <Link href={`/document/${document.id}`} className="hover:underline">{document.filename}</Link>
          </DialogTitle>
        </div>
        <DialogDescription render={<div />}>
          <DocumentFacts document={document} stateControl={admin && ["indexed", "inactive"].includes(document.status)
            ? <ActiveSwitch document={document} /> : undefined} />
        </DialogDescription>
      </DialogHeader>

      {document.summary && (
        <section aria-label="Summary" className="grid gap-2 rounded-xl border bg-card p-4">
          <h3 className="text-sm font-semibold">Summary</h3>
          <p className="text-sm leading-relaxed text-foreground/85">{document.summary}</p>
        </section>
      )}

      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-wrap gap-2">
          {document.status === "indexed" && <Link href={`/chat?document=${document.id}`} className={buttonVariants()}>
            <MessageSquare /> Ask about this document
          </Link>}
          {WITH_PDF.includes(document.status) && (
            <>
              {!isSpreadsheet(document) && <Button variant="outline" onClick={() => view({ documentId: document.id, filename: document.filename })}>
                <Eye /> View PDF
              </Button>}
              {document.original_available && <OriginalFile documentId={document.id} filename={document.filename} />}
            </>
          )}
          {document.status === "indexed" && (
            <Link href={exploreHref("map", { space: document.space_id, document: document.id })} className={buttonVariants({ variant: "outline" })}>
              <Network /> Explore in graph
            </Link>
          )}
          <Link href={`/document/${document.id}`} className={buttonVariants({ variant: "ghost" })}>
            <Maximize2 /> Open full page
          </Link>
        </div>
        {admin && document.status === "pending_review" && <ReviewActions
          key={`${document.id}:${document.would_replace.map((version) => version.id).join(",")}`} document={document} />}
        {admin && document.status === "failed" && (
          <Button variant="outline" disabled={run.isPending}
            onClick={() => run.mutate({ action: () => post(`/documents/${document.id}/retry`), success: `${document.filename} is queued again.` })}>
            <RotateCcw /> Retry
          </Button>
        )}
      </div>

      {document.would_replace.length > 0 && (
        <Alert>
          <AlertTitle>Replaces the current version</AlertTitle>
          <AlertDescription>
            {document.would_replace.map((old) => (
              <span key={old.id} className="mt-1 grid gap-0.5">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-foreground wrap-anywhere">{old.filename}</span>
                  <Tag>{STATUS_LABELS[old.status]}</Tag>
                </span>
                <span>Uploaded by {old.uploaded_by.name}</span>
                <span className="text-xs">Ready {formatDate(old.indexed_at)}</span>
              </span>
            ))}
          </AlertDescription>
        </Alert>
      )}
      {document.status === "rejected" && document.review_note && (
        <Alert className="border-orange-200 bg-orange-50 text-orange-950 dark:border-orange-400/25 dark:bg-orange-400/10 dark:text-orange-200">
          <AlertTitle>Rejected by {document.reviewed_by?.name}</AlertTitle>
          <AlertDescription className="text-orange-900 dark:text-orange-200/90">{document.review_note}</AlertDescription>
        </Alert>
      )}
      {processing.error && document.status === "failed" && (
        <Alert variant="destructive">
          <AlertTitle>Last error</AlertTitle>
          <AlertDescription>{processing.error}</AlertDescription>
        </Alert>
      )}

      <section aria-label="Document activity" className="grid gap-2">
        <h3 className="text-sm font-semibold">Document activity</h3>
        <DocumentActivity document={document} />
      </section>

      {((usage && usage.cost_usd > 0) || (admin && document.knowledge)) && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          {usage && usage.cost_usd > 0 && <UsageField usage={usage} />}
          {admin && document.knowledge && <KnowledgeField knowledge={document.knowledge} />}
        </div>
      )}

      <div className="grid gap-3 rounded-lg border p-3">
        <IndexingStages document={document} />
        <details className="group">
          <summary className="flex cursor-pointer items-center gap-1.5 text-sm font-medium">
            <ChevronRight aria-hidden className="size-3.5 transition-transform group-open:rotate-90" /> History
          </summary>
          <div className="pt-3"><StatusTimeline document={document} /></div>
        </details>
      </div>


      {(admin && DELETABLE.includes(document.status)) || (!admin && own && document.status === "pending_review") ? (
        <div className="flex justify-end border-t pt-3">
          <DeleteAction document={document} onDone={onClose} withdraw={!admin} />
        </div>
      ) : null}
    </>
  );
}

export function DocumentDialog({ documentId, onClose }: { documentId: string | null; onClose: () => void }) {
  const query = useDocument(documentId);

  return (
    <Dialog open={documentId !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[90dvh] flex-col gap-0 overflow-hidden p-0 sm:max-w-3xl [&>[data-slot=dialog-close]]:right-5">
        <div data-slot="document-dialog-body" className="grid min-h-0 auto-rows-max gap-4 overflow-y-auto p-4">
          {query.data ? (
            <DocumentBody document={query.data} onClose={onClose} />
          ) : query.error ? (
            <div className="grid gap-3">
              <DialogTitle>Document unavailable</DialogTitle>
              <QueryError error={query.error} retry={() => void query.refetch()} />
            </div>
          ) : (
            <div className="grid gap-3">
              <DialogTitle className="sr-only">Loading document</DialogTitle>
              <Skeleton className="h-10 w-2/3" />
              <Skeleton className="h-24 w-full" />
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
