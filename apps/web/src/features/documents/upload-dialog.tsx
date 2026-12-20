"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CloudUpload, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { QueryError } from "@/components/query-error";
import { FileIcon, StatusBadge } from "@/features/documents/status-badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ApiError, api, post, upload } from "@/lib/api";
import { useSpaces, DEFAULT_SPACE_ID } from "@/lib/catalogs";
import { useMe } from "@/lib/auth";
import { closestNames, useReplaceable } from "@/lib/documents";
import { ACCEPTED_FILES, formatBytes, formatPageCount } from "@/lib/format";
import { invalidateKnowledge } from "@/lib/query-keys";
import type { KnowledgeDocument, SpaceId } from "@/lib/types";
import { cn } from "@/lib/utils";

const MAX_BYTES = 20 * 1024 * 1024;
const EXTENSIONS = ACCEPTED_FILES.split(",");
const BY_NAME = "by-name";

interface Item {
  file: File;
  /** The document it is uploaded to replace, or null to replace only one of its own name. */
  replaces: string | null;
  state: "ready" | "uploading" | "done" | "error";
  progress: number;
  error: string | null;
  result: KnowledgeDocument | null;
}

function toItem(file: File): Item {
  const extension = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
  const error = !EXTENSIONS.includes(extension)
    ? "Only PDF, Word, Excel, PowerPoint and CSV files are accepted. Save the file as a PDF and upload that."
    : file.size > MAX_BYTES
      ? "The file is larger than 20 MB."
      : null;
  return { file, replaces: null, state: error ? "error" : "ready", progress: 0, error, result: null };
}

/** A drop zone for dropped or chosen files, laid out as one row when `compact`. */
export function DropZone({ onFiles, compact = false, className }: {
  onFiles: (files: File[]) => void;
  compact?: boolean;
  className?: string;
}) {
  const [over, setOver] = useState(false);
  return (
    <label
      onDragOver={(event) => {
        event.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => {
        event.preventDefault();
        setOver(false);
        // Dropped text or links carry no files.
        if (event.dataTransfer.files.length) onFiles(Array.from(event.dataTransfer.files));
      }}
      title={compact ? "PDF, Office or CSV files, up to 20 MB" : undefined}
      className={cn(
        "relative flex cursor-pointer items-center rounded-xl border-dashed border-input transition-colors hover:border-primary/60 hover:bg-accent/50 has-focus-visible:border-primary has-focus-visible:ring-3 has-focus-visible:ring-ring/40",
        compact ? "gap-3 border bg-card px-3.5 py-2.5 text-left shadow-xs" : "flex-col justify-center gap-2 border-2 px-6 py-8 text-center",
        over && "border-primary bg-accent",
        className,
      )}
    >
      <span className={cn("flex shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary", compact ? "size-9" : "size-11")}>
        <CloudUpload aria-hidden className="size-5" />
      </span>
      {compact ? (
        <span className="grid min-w-0">
          <span className="text-sm font-medium">Upload documents</span>
          <span className="text-xs text-muted-foreground">
            <span className="pointer-coarse:hidden">Drop files here or <span className="text-primary underline underline-offset-4">browse</span></span>
            <span className="hidden pointer-coarse:inline">PDF, Office or CSV files, up to 20 MB</span>
          </span>
        </span>
      ) : (
        <>
          <span className="text-sm font-medium pointer-coarse:hidden">
            Drag and drop files here, or <span className="text-primary underline underline-offset-4">browse</span>
          </span>
          <span className="hidden text-sm font-medium text-primary pointer-coarse:inline">Choose files</span>
          <span className="text-xs text-balance text-muted-foreground">
            PDF, Word, Excel, PowerPoint or CSV, each up to 20 MB and 100 pages.
          </span>
          <span className="text-xs text-balance text-muted-foreground">
            Hidden slides and speaker notes are left out.
          </span>
        </>
      )}
      <input type="file" multiple accept={ACCEPTED_FILES} className="sr-only"
        onChange={(event) => {
          if (event.target.files?.length) onFiles(Array.from(event.target.files));
          event.target.value = "";
        }} />
    </label>
  );
}

/** Which document a file replaces, as its name alone cannot tell a new edition from another document. */
function ReplacesSelect({ item, documents, onChange }: { item: Item; documents: KnowledgeDocument[]; onChange: (id: string | null) => void }) {
  const options = [
    { value: BY_NAME, label: "Only a document with the same name" },
    ...closestNames(documents, item.file.name).map(({ id, filename }) => ({ value: id, label: filename })),
  ];
  return (
    <div className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
      Replaces
      <Select value={item.replaces ?? BY_NAME} items={options}
        onValueChange={(value) => onChange(value === BY_NAME ? null : value)}>
        <SelectTrigger size="sm" aria-label={`Document that ${item.file.name} replaces`} className="min-w-0 flex-1 text-xs"><SelectValue /></SelectTrigger>
        <SelectContent align="start" alignItemWithTrigger={false} className="max-h-72">
          {options.map(({ value, label }) => <SelectItem key={value} value={value} className="text-xs"><span className="min-w-0 whitespace-normal wrap-anywhere">{label}</span></SelectItem>)}
        </SelectContent>
      </Select>
    </div>
  );
}

function ItemRow({ item, documents, uploading, onRemove, onReplaces, onResult }: {
  item: Item;
  documents: KnowledgeDocument[];
  uploading: boolean;
  onRemove: () => void;
  onReplaces: (id: string | null) => void;
  onResult: (result: KnowledgeDocument) => void;
}) {
  const me = useMe();
  const queryClient = useQueryClient();
  const result = item.result;
  const replaces = result?.would_replace ?? [];

  const approve = useMutation({
    mutationFn: (document: KnowledgeDocument) => post<KnowledgeDocument>(`/documents/${document.id}/approve`, {
      replace_confirmed: true, replacement_ids: document.would_replace.map((version) => version.id),
    }),
    onSuccess: async (approved) => {
      toast.success(`${approved.filename} is queued. It replaces the older version once indexed.`);
      onResult(approved);
      await invalidateKnowledge(queryClient);
    },
    onError: (error, document) => {
      toast.error(error.message);
      if (error instanceof ApiError && error.code === "REPLACE_CONFIRMATION_REQUIRED") {
        void api<KnowledgeDocument>(`/documents/${document.id}`).then(onResult).catch(() => undefined);
      }
    },
  });

  return (
    <li className="flex items-start gap-3 py-2.5">
      <FileIcon format={item.file.name.split(".").pop()?.toLowerCase() ?? ""} className="size-8" />
      <div className="grid min-w-0 flex-1 gap-1">
        <div className="flex items-center justify-between gap-2">
          <span className="truncate text-sm font-medium">{item.file.name}</span>
          <span className="shrink-0 text-xs text-muted-foreground">{formatBytes(item.file.size)}</span>
        </div>
        {item.state === "ready" && !uploading && documents.length > 0 && <ReplacesSelect item={item} documents={documents} onChange={onReplaces} />}
        {item.state === "uploading" && (
          <div className="grid gap-1">
            <Progress value={item.progress} label={`Uploading ${item.file.name}`} />
            <span className="text-xs text-muted-foreground">
              {item.progress < 100 ? `Uploading… ${item.progress}%` : "Checking the file…"}
            </span>
          </div>
        )}
        {item.state === "error" && <p className="text-xs text-destructive">{item.error}</p>}
        {result && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <StatusBadge status={result.status} />
            {formatPageCount(result)}
            {replaces.length > 0 && <span className="wrap-anywhere">· replaces {replaces.map((version) => version.filename).join(" and ")} when approved</span>}
            {me.data?.user.role === "admin" && result.status === "pending_review" && replaces.length > 0 && (
              <Button size="xs" variant="soft" disabled={approve.isPending} onClick={() => approve.mutate(result)}>Approve and replace</Button>
            )}
          </div>
        )}
      </div>
      {item.state === "ready" && (
        <Button size="icon-xs" variant="ghost" aria-label={`Remove ${item.file.name}`} disabled={uploading} onClick={onRemove}>
          <X />
        </Button>
      )}
    </li>
  );
}

export function UploadDialog({ initialFiles, onClose }: { initialFiles: File[]; onClose: () => void }) {
  const me = useMe();
  const queryClient = useQueryClient();
  const [items, setItems] = useState<Item[]>(() => initialFiles.map(toItem));
  const spaces = useSpaces();
  const choices = (spaces.data ?? []).map(({ id, name }) => ({ value: id, label: name }));
  const [space, setSpace] = useState<SpaceId>(DEFAULT_SPACE_ID);
  const replaceable = useReplaceable(space);
  const admin = me.data?.user.role === "admin";
  const quota = me.data?.quota;
  // A lowered limit can leave more uploads waiting than it allows.
  const slotsLeft = quota?.max_pending_uploads == null ? null : Math.max(0, quota.max_pending_uploads - quota.pending_uploads);
  const ready = items.filter((item) => item.state === "ready").length;
  const uploading = items.some((item) => item.state === "uploading");
  const started = items.some((item) => item.state === "done" || item.state === "uploading");

  // Set before the first upload starts, so a second click can't send the files twice.
  const submitting = useRef(false);
  // Leaving the dialog cancels the upload in progress and the ones after it.
  const cancel = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    cancel.current = controller;
    return () => controller.abort();
  }, []);

  function chooseSpace(next: SpaceId) {
    setSpace(next);
    // A document is replaced by one of its own space.
    setItems((current) => current.map((item) => ({ ...item, replaces: null })));
  }

  function update(index: number, changes: Partial<Item>) {
    setItems((current) => current.map((item, i) => (i === index ? { ...item, ...changes } : item)));
  }

  async function submit() {
    const signal = cancel.current?.signal;
    if (submitting.current || !signal) return;
    submitting.current = true;
    try {
      for (const [index, item] of items.entries()) {
        if (item.state !== "ready") continue;
        if (signal.aborted) break;
        update(index, { state: "uploading", progress: 0 });
        const form = new FormData();
        form.append("file", item.file);
        form.append("space_id", space);
        if (item.replaces) form.append("replaces", item.replaces);
        try {
          const result = await upload<KnowledgeDocument>("/documents", form, (progress) => update(index, { progress }), signal);
          update(index, { state: "done", progress: 100, result });
        } catch (error) {
          update(index, { state: "error", error: error instanceof Error ? error.message : "The upload failed." });
        }
      }
    } finally {
      // A batch whose every file failed leaves the dialog open for another try.
      submitting.current = false;
    }
    await invalidateKnowledge(queryClient);
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !uploading && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Upload documents</DialogTitle>
          <DialogDescription>
            {admin
              ? "Your uploads are indexed right away. A file that replaces an indexed version waits for your confirmation."
              : "An admin reviews each upload before answers can use it."}
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4">
          {!started && (
            <div className="grid gap-1.5">
              <span className="text-sm font-medium">Space</span>
              <SegmentedControl className="max-w-full flex-wrap [&_button]:min-w-0 [&_button]:max-w-full [&_button]:truncate" label="Space" options={choices} value={space} onChange={chooseSpace} />
            </div>
          )}
          {!started && <DropZone onFiles={(files) => setItems((current) => [...current, ...files.map(toItem)])} />}
          {replaceable.error && !started && <QueryError error={replaceable.error} retry={() => void replaceable.refetch()} />}
          {slotsLeft !== null && !started && (
            <Alert className={cn(slotsLeft < ready && "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-400/30 dark:bg-amber-400/10 dark:text-amber-200")}>
              <AlertDescription>
                {slotsLeft === 0
                  ? `All ${quota?.max_pending_uploads} upload slots are waiting for review. Withdraw an upload or wait for an admin.`
                  : `${slotsLeft} of ${quota?.max_pending_uploads} upload slots free. A slot is freed once an admin reviews the upload.`}
              </AlertDescription>
            </Alert>
          )}
          {items.length > 0 && (
            <ul className="max-h-72 divide-y overflow-y-auto rounded-lg border px-3">
              {items.map((item, index) => (
                <ItemRow key={`${item.file.name}-${index}`} item={item} documents={replaceable.data ?? []} uploading={uploading}
                  onReplaces={(replaces) => update(index, { replaces })}
                  onRemove={() => setItems((current) => current.filter((_, i) => i !== index))}
                  onResult={(result) => update(index, { result })} />
              ))}
            </ul>
          )}
        </div>

        <DialogFooter>
          {started ? (
            <Button disabled={uploading} onClick={onClose}>{uploading ? "Uploading…" : "Done"}</Button>
          ) : (
            <>
              <Button variant="ghost" onClick={onClose}>Cancel</Button>
              <Button disabled={ready === 0 || slotsLeft === 0} onClick={submit}>
                Upload {ready > 1 ? `${ready} files` : "file"}
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
