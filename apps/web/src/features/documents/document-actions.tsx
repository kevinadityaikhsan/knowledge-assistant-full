"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Trash2, X } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, post, remove } from "@/lib/api";
import { invalidateKnowledge } from "@/lib/query-keys";
import type { KnowledgeDocument } from "@/lib/types";

/** A document action and what to say once it succeeds. The mutation reports the outcome itself, so
 * the message shows even when the action closes the dialog that started it. */
export function useDocumentAction(onDone?: () => void) {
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

export function ReviewActions({ document }: { document: KnowledgeDocument }) {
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

export function DeleteAction({ document, onDone, withdraw }: { document: KnowledgeDocument; onDone: () => void; withdraw: boolean }) {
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
