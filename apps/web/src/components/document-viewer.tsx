"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import Link from "next/link";
import { createContext, useCallback, useContext, useMemo, useState } from "react";
import { toast } from "sonner";

import { PdfView } from "@/components/pdf-view";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { api, post } from "@/lib/api";
import { formatPages } from "@/lib/format";
import type { Proof } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

export interface ViewerTarget {
  documentId: string;
  filename: string;
  page?: number;
  pageEnd?: number;
  /** Words of the page to mark on it. */
  quotes?: string[];
  /** An answer whose proof of a citation is found on the page and marked, as one marker or every marker of a source. */
  proof?: { messageId: string; source: number; marker?: number };
}

const ViewerContext = createContext<(target: ViewerTarget) => void>(() => undefined);

/** Opens a document's PDF in a dialog at a page, from anywhere in the signed-in app. */
export function useDocumentViewer() {
  return useContext(ViewerContext);
}

function fileLink(documentId: string, page: number) {
  return api<{ url: string }>(`/documents/${documentId}/file-link?page=${page}`);
}

/** Opens the PDF in a tab opened at once on click, so popup blockers allow it. */
export async function openInNewTab(documentId: string, page: number) {
  const tab = window.open("about:blank", "_blank");
  try {
    const { url } = await fileLink(documentId, page);
    if (tab) tab.location.href = url;
    else toast.error("The browser blocked the new tab.", { action: { label: "Open PDF", onClick: () => window.open(url, "_blank") } });
  } catch (error) {
    tab?.close();
    toast.error(error instanceof Error ? error.message : "The document couldn't be opened.");
  }
}

/** The quotes of one marker, or of every marker that cites the source. */
export function proofQuotes(proofs: Proof[], source: number, marker?: number): string[] {
  const own = marker === undefined ? proofs.filter((proof) => proof.source === source) : [proofs[marker]].filter((proof) => proof?.source === source);
  return [...new Set(own.flatMap((proof) => proof.quotes))];
}

/** A document's PDF at a page with its quotes marked, filling the column it is in. */
export function DocumentPdf({ target }: { target: ViewerTarget }) {
  const { documentId, filename, page = 1, proof } = target;
  const found = useQuery({
    queryKey: queryKeys.messages.proof(proof?.messageId ?? ""),
    queryFn: () => post<{ proofs: Proof[] }>(`/messages/${proof!.messageId}/proof`),
    enabled: !!proof && !target.quotes,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });
  const quotes = useMemo(() => target.quotes ?? (proof && found.data ? proofQuotes(found.data.proofs, proof.source, proof.marker) : []),
    [target.quotes, proof, found.data]);
  // File links expire after five minutes, so a document not open yet asks for a fresh one.
  const link = useCallback(() => fileLink(documentId, page).then(({ url }) => url.split("#")[0]), [documentId, page]);
  return <PdfView documentId={documentId} link={link} title={filename} page={page} quotes={quotes} waiting={found.isLoading} />;
}

export function DocumentViewerProvider({ children }: { children: React.ReactNode }) {
  const [target, setTarget] = useState<ViewerTarget | null>(null);
  const [open, setOpen] = useState(false);
  const show = useCallback((next: ViewerTarget) => {
    setTarget(next);
    setOpen(true);
  }, []);

  return (
    <ViewerContext.Provider value={show}>
      {children}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex h-[92dvh] flex-col max-sm:h-dvh max-sm:max-w-none max-sm:rounded-none max-sm:p-3 sm:max-w-4xl">
          {target && <>
            <DialogHeader className="flex-row items-start justify-between gap-3 pr-8">
              <div className="grid min-w-0 gap-1">
                <DialogTitle className="wrap-anywhere">{target.filename}</DialogTitle>
                <DialogDescription className="flex flex-wrap items-baseline gap-x-4">
                  <span>{target.page ? `Opened at ${formatPages(target.page, target.pageEnd ?? target.page)}` : "PDF"}</span>
                  <Link href={`/document/${target.documentId}`} onClick={() => setOpen(false)} className="font-medium text-foreground underline-offset-4 hover:underline">About this document</Link>
                </DialogDescription>
              </div>
              <Button size="sm" variant="outline" aria-label="Open in new tab" onClick={() => openInNewTab(target.documentId, target.page ?? 1)}>
                <ExternalLink /> <span className="max-sm:sr-only">Open in new tab</span>
              </Button>
            </DialogHeader>
            <DocumentPdf target={target} />
          </>}
        </DialogContent>
      </Dialog>
    </ViewerContext.Provider>
  );
}
