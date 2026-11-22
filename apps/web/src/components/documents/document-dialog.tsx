"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronRight, Eye, Maximize2, MessageSquare, Network, RotateCcw, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { useDocumentViewer } from "@/components/document-viewer";
import { ActiveSwitch } from "@/components/documents/document-row";
import { IndexingStages, StatusTimeline } from "@/components/documents/indexing-record";
import { OriginalFile } from "@/components/documents/original-file";
import { useDocument } from "@/components/documents/queries";
import { DocumentFacts, FileIcon } from "@/components/documents/status-badge";
import { QueryError } from "@/components/query-error";
import { Tag } from "@/components/tag";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, post, remove } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { STATUS_LABELS, formatDate, formatTokens, formatUsd } from "@/lib/format";
import { invalidateKnowledge } from "@/lib/query-keys";
import type { DocumentStatus, KnowledgeDocument } from "@/lib/types";

const WITH_PDF: DocumentStatus[] = ["pending_review", "queued", "processing", "indexed", "inactive", "failed"];
const DELETABLE: DocumentStatus[] = ["pending_review", "queued", "indexed", "inactive", "failed"];

const REJECTIONS: Record<string, string> = {
  entity_not_in_text: "names not in the text",
  quote_not_in_text: "quotes not in the text",
  number_not_in_quote: "values not in the quote",
  number_not_in_text: "conditions not in the text",
  unknown_entity: "facts about unknown entities",
  no_object_or_value: "facts without an object or value",
  this_document: "the document itself",
};

export function KnowledgeField({ knowledge }: { knowledge: NonNullable<KnowledgeDocument["knowledge"]> }) {
  const rejected = Object.entries(knowledge.rejected);
  const total = rejected.reduce((sum, [, count]) => sum + count, 0);
  return (
    <DocumentMetrics title="Knowledge graph" rows={[
      ["Entities", formatTokens(knowledge.entities)],
      ["Facts", formatTokens(knowledge.facts)],
      ["Joined entities", formatTokens(knowledge.merged)],
      ["Set aside by checks", formatTokens(total), rejected.map(([reason, count]) => `${count} ${REJECTIONS[reason] ?? reason}`).join(", ") || undefined],
    ]} />
  );
}

export function UsageField({ usage }: { usage: NonNullable<KnowledgeDocument["usage"]> }) {
  return (
    <DocumentMetrics title="LLM usage in total" rows={[
      ["Cost", formatUsd(usage.cost_usd)],
      ["Input tokens", formatTokens(usage.input_tokens)],
      ["Output tokens", formatTokens(usage.output_tokens)],
    ]} />
  );
}

function DocumentMetrics({ title, rows }: { title: string; rows: [string, string, string?][] }) {
  return (
    <section aria-label={title} className="grid min-w-0 content-start gap-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      <dl className="divide-y rounded-lg border bg-muted/20">
        {rows.map(([label, value, hint]) => (
          <div key={label} className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-3 px-3 py-2.5">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd title={hint} className="text-right text-sm font-medium whitespace-nowrap tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

export function DocumentActivity({ document }: { document: KnowledgeDocument }) {
  const events = [
    { label: "Uploaded", by: document.uploaded_by.name, at: document.uploaded_at },
    { label: "Reviewed", by: document.reviewed_by?.name, at: document.reviewed_at },
    { label: document.status === "failed" ? "Attempt ended" : "Indexed", by: null, at: document.processing.finished_at },
  ];
  return (
    <dl className="@container divide-y rounded-lg border bg-muted/20">
      {events.map(({ label, by, at }) => (by || at) && (
        <div key={label} className="grid grid-cols-[4.5rem_minmax(0,1fr)] items-baseline gap-x-3 gap-y-1 px-3 py-2.5 @lg:grid-cols-[4.5rem_minmax(0,1fr)_auto]">
          <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
          <dd className="contents text-sm">
            {by && <span className="min-w-0 font-medium wrap-anywhere">{by}</span>}
            {at && <time dateTime={at} className="col-span-full text-xs text-muted-foreground tabular-nums @lg:col-span-1 @lg:col-start-3 @lg:row-start-1 @lg:text-right">{formatDate(at)}</time>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** A document action and what to say once it succeeds. The mutation reports the outcome itself, so
 * the message shows even when the action closes the dialog that started it. */
function useDocumentAction(onDone?: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ action }: { action: () => Promise<unknown>; success?: string }) => action(),
    onSuccess: async (_, { success }) => {
      if (success) toast.success(success);
      onDone?.();
      await invalidateKnowledge(queryClient);
    },
    onError: (error) => {
      toast.error(error.message);
      if (error instanceof ApiError && error.status === 409) void invalidateKnowledge(queryClient);
    },
  });
}

function ReviewActions({ document }: { document: KnowledgeDocument }) {
  const [confirmReplace, setConfirmReplace] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState("");
  const run = useDocumentAction();
  const replaces = document.would_replace.length > 0;

  if (rejecting) {
    return (
      <div className="grid w-full gap-2 rounded-lg border border-orange-200 bg-orange-50/60 p-3 dark:border-orange-400/25 dark:bg-orange-400/10">
        <label htmlFor="reject-note" className="text-sm font-medium">Why is this upload rejected?</label>
        <Textarea id="reject-note" autoFocus placeholder="The uploader sees this reason." value={note} maxLength={1000}
          rows={2} className="bg-card" onChange={(event) => setNote(event.target.value)} />
        <div className="flex justify-end gap-2">
          <Button size="sm" variant="ghost" onClick={() => setRejecting(false)}>Cancel</Button>
          <Button size="sm" variant="danger" disabled={run.isPending || !note.trim()}
            onClick={() => run.mutate({ action: () => post(`/documents/${document.id}/reject`, { note }), success: `${document.filename} was rejected.` })}>
            Reject upload
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Button variant="destructive" onClick={() => setRejecting(true)}><X /> Reject…</Button>
        <Button disabled={run.isPending || (replaces && !confirmReplace)}
          onClick={() => run.mutate({
            action: () => post(`/documents/${document.id}/approve`, {
              replace_confirmed: confirmReplace, replacement_ids: document.would_replace.map((version) => version.id),
            }),
            success: `${document.filename} is approved and queued for indexing.`,
          })}>
          <Check /> Approve
        </Button>
      </div>
      {replaces && (
        <label className="flex items-center justify-end gap-2 text-sm">
          <Checkbox checked={confirmReplace} onCheckedChange={(checked) => setConfirmReplace(checked === true)} />
          Replace the current version once this one is indexed
        </label>
      )}
    </div>
  );
}

function DeleteAction({ document, onDone, withdraw }: { document: KnowledgeDocument; onDone: () => void; withdraw: boolean }) {
  const [confirming, setConfirming] = useState(false);
  const run = useDocumentAction(() => {
    setConfirming(false);
    onDone();
  });
  return (
    <>
      <Button size="sm" variant={withdraw ? "outline" : "ghost"} className={withdraw ? undefined : "text-destructive hover:bg-destructive/10 hover:text-destructive"}
        onClick={() => setConfirming(true)}>
        <Trash2 /> {withdraw ? "Withdraw upload" : "Delete document"}
      </Button>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={withdraw ? "Withdraw this upload?" : "Delete this document?"}
        description={withdraw
          ? "The request and its PDF are removed, and the upload slot is freed. The record stays for audit."
          : "Its knowledge is removed from the space and the PDF is deleted. The record stays for audit."}
        confirmLabel={withdraw ? "Withdraw" : "Delete"}
        pending={run.isPending}
        onConfirm={() => run.mutate({
          action: () => remove(`/documents/${document.id}`),
          success: withdraw ? "Upload withdrawn. Its slot is free again." : `${document.filename} was deleted.`,
        })}
      />
    </>
  );
}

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
              <Button variant="outline" onClick={() => view({ documentId: document.id, filename: document.filename })}>
                <Eye /> View PDF
              </Button>
              {document.original_available && <OriginalFile documentId={document.id} filename={document.filename} />}
            </>
          )}
          {document.status === "indexed" && (
            <Link href={`/graph/${document.space_id}?document=${document.id}&view=map`} className={buttonVariants({ variant: "outline" })}>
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
                <span className="text-xs">Indexed {formatDate(old.indexed_at)}</span>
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
        <div data-slot="document-dialog-body" className="grid min-h-0 gap-4 overflow-y-auto p-4">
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
