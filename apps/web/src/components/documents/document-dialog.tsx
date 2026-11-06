"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Eye, Maximize2, MessageSquare, Network, RotateCcw, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { useDocumentViewer } from "@/components/document-viewer";
import { ActiveSwitch, invalidateDocuments } from "@/components/documents/document-row";
import { IndexingStages, StatusTimeline } from "@/components/documents/indexing-record";
import { FileIcon, StatusBadge, stageText } from "@/components/documents/status-badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, api, post, remove } from "@/lib/api";
import { useMe } from "@/lib/auth";
import {
  SPACE_NAMES,
  STATUS_LABELS,
  formatBytes,
  formatDate,
  formatPageCount,
  formatTokens,
  formatUsd,
} from "@/lib/format";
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
    <Field label="Knowledge graph">
      {knowledge.entities} entities · {knowledge.facts} facts
      <span className="block text-xs text-muted-foreground"
        title={rejected.map(([reason, count]) => `${count} ${REJECTIONS[reason] ?? reason}`).join(", ") || undefined}>
        {knowledge.merged} joined other entities · {total} set aside by checks
      </span>
    </Field>
  );
}

export function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

function useDocumentAction(document: KnowledgeDocument, onDone?: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (action: () => Promise<unknown>) => action(),
    onSuccess: async () => {
      await invalidateDocuments(queryClient);
      onDone?.();
    },
    onError: (error) => {
      toast.error(error.message);
      if (error instanceof ApiError && error.status === 409) void invalidateDocuments(queryClient);
    },
  });
}

function ReviewActions({ document }: { document: KnowledgeDocument }) {
  const [confirmReplace, setConfirmReplace] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState("");
  const run = useDocumentAction(document);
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
            onClick={() => run.mutate(() => post(`/documents/${document.id}/reject`, { note }), {
              onSuccess: () => toast.success(`${document.filename} was rejected.`),
            })}>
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
          onClick={() => run.mutate(() => post(`/documents/${document.id}/approve`, {
            replace_confirmed: confirmReplace, replacement_ids: document.would_replace.map((version) => version.id),
          }), {
            onSuccess: () => toast.success(`${document.filename} is approved and queued for indexing.`),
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
  const run = useDocumentAction(document, () => {
    setConfirming(false);
    toast.success(withdraw ? "Upload withdrawn. Its slot is free again." : `${document.filename} was deleted.`);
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
        onConfirm={() => run.mutate(() => remove(`/documents/${document.id}`))}
      />
    </>
  );
}

function DocumentBody({ document, onClose }: { document: KnowledgeDocument; onClose: () => void }) {
  const me = useMe();
  const view = useDocumentViewer();
  const run = useDocumentAction(document);
  const admin = me.data?.user.role === "admin";
  const own = document.uploaded_by.user_id === me.data?.user.id;
  const usage = document.usage;
  const stage = stageText(document);
  const { processing } = document;

  return (
    <>
      <DialogHeader className="flex-row items-start gap-3 pr-8">
        <FileIcon format={document.source_format} className="size-10" />
        <div className="grid min-w-0 gap-1">
          <DialogTitle className="wrap-anywhere">
            <Link href={`/document/${document.id}`} className="hover:underline">{document.filename}</Link>
          </DialogTitle>
          <DialogDescription>
            {SPACE_NAMES[document.space_id]} · {document.source_format.toUpperCase()} · {formatBytes(document.size_bytes)} ·{" "}
            {formatPageCount(document.page_count)}
          </DialogDescription>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <StatusBadge status={document.status} />
            {stage && <span className="text-xs text-muted-foreground">{stage}</span>}
          </div>
        </div>
      </DialogHeader>

      {document.summary && <p className="text-sm leading-relaxed text-muted-foreground">{document.summary}</p>}

      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-wrap gap-2">
          <Link href={`/document/${document.id}`} className={buttonVariants({ variant: "soft" })}>
            <Maximize2 /> Open full page
          </Link>
          {WITH_PDF.includes(document.status) && (
            <Button variant="outline" onClick={() => view({ documentId: document.id, filename: document.filename })}>
              <Eye /> View PDF
            </Button>
          )}
          {document.status === "indexed" && (
            <>
              <Link href={`/chat?document=${document.id}`} className={buttonVariants({ variant: "outline" })}>
                <MessageSquare /> Ask about this document
              </Link>
              <Link href={`/graph/${document.space_id}?document=${document.id}&view=map`} className={buttonVariants({ variant: "outline" })}>
                <Network /> Explore in graph
              </Link>
            </>
          )}
        </div>
        {admin && document.status === "pending_review" && <ReviewActions
          key={`${document.id}:${document.would_replace.map((version) => version.id).join(",")}`} document={document} />}
        {admin && (document.status === "indexed" || document.status === "inactive") && (
          <div className="rounded-lg border px-3 py-1.5"><ActiveSwitch document={document} withLabel /></div>
        )}
        {admin && document.status === "failed" && (
          <Button variant="outline" disabled={run.isPending}
            onClick={() => run.mutate(() => post(`/documents/${document.id}/retry`))}>
            <RotateCcw /> Retry
          </Button>
        )}
      </div>

      {document.would_replace.length > 0 && (
        <Alert>
          <AlertTitle>Replaces the current version</AlertTitle>
          <AlertDescription>
            {document.would_replace.map((old) => (
              <span key={old.id} className="block">
                {old.filename} · {STATUS_LABELS[old.status]} · indexed {formatDate(old.indexed_at)} by {old.uploaded_by.name}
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

      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-lg bg-muted/50 p-3 sm:grid-cols-3">
        <Field label="Uploaded">{document.uploaded_by.name}<br />{formatDate(document.uploaded_at)}</Field>
        {document.reviewed_by && (
          <Field label="Reviewed">{document.reviewed_by.name}<br />{formatDate(document.reviewed_at)}</Field>
        )}
        {processing.finished_at && <Field label="Indexed">{formatDate(processing.finished_at)}</Field>}
        {admin && document.knowledge && <KnowledgeField knowledge={document.knowledge} />}
        {usage && usage.cost_usd > 0 && (
          <Field label="LLM usage in total">
            {formatUsd(usage.cost_usd)}
            <span className="block text-xs text-muted-foreground">
              {formatTokens(usage.input_tokens)} in · {formatTokens(usage.output_tokens)} out
            </span>
          </Field>
        )}
      </dl>

      <div className="grid gap-3 rounded-lg border p-3">
        <IndexingStages document={document} />
        <div className="grid gap-2">
          <h3 className="text-sm font-medium">History</h3>
          <StatusTimeline document={document} />
        </div>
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
  const query = useQuery({
    queryKey: ["document", documentId],
    queryFn: () => api<KnowledgeDocument>(`/documents/${documentId}`),
    enabled: documentId !== null,
    refetchInterval: (q) => (["queued", "processing"].includes(q.state.data?.status ?? "") ? 2000 : false),
  });

  return (
    <Dialog open={documentId !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] gap-4 overflow-y-auto sm:max-w-2xl">
        {query.data ? (
          <DocumentBody document={query.data} onClose={onClose} />
        ) : (
          <div className="grid gap-3">
            <DialogTitle className="sr-only">Loading document</DialogTitle>
            <Skeleton className="h-10 w-2/3" />
            <Skeleton className="h-24 w-full" />
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
