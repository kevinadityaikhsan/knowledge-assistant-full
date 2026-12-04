"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useState } from "react";
import { toast } from "sonner";

import { PdfView } from "@/components/pdf-view";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { api, post } from "@/lib/api";
import { formatPages } from "@/lib/format";
import { queryKeys } from "@/lib/query-keys";

export interface ViewerTarget {
  documentId: string;
  filename: string;
  page?: number;
  pageEnd?: number;
  /** Words of the page to mark on it. */
  quote?: string;
  /** An answer's claims, whose proof on the page is found and marked. */
  proof?: { messageId: string; source: number; claims: string[] };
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

/** A document's PDF at a page with its quotes marked, filling the column it is in. */
export function DocumentPdf({ target }: { target: ViewerTarget }) {
  const { documentId, filename, page = 1, quote, proof } = target;
  // File links expire after five minutes, so every opening fetches a fresh one.
  const link = useQuery({
    queryKey: queryKeys.fileLink(documentId, page),
    queryFn: () => fileLink(documentId, page),
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  const found = useQuery({
    queryKey: queryKeys.messages.proof(proof?.messageId ?? "", proof?.source ?? 0, proof?.claims ?? []),
    queryFn: () => post<{ quotes: string[] }>(`/messages/${proof!.messageId}/proof`, { source: proof!.source, claims: proof!.claims }),
    enabled: !!proof?.claims.length,
    staleTime: Infinity,
    retry: false,
  }).data?.quotes;
  const quotes = useMemo(() => found ?? (quote ? [quote] : []), [found, quote]);
  if (link.error) return (
    <Alert variant="destructive">
      <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
        {link.error.message}
        <Button size="sm" variant="outline" disabled={link.isFetching} onClick={() => void link.refetch()}>Try again</Button>
      </AlertDescription>
    </Alert>
  );
  return link.data
    ? <PdfView key={link.data.url} url={link.data.url.split("#")[0]} title={filename} page={page} quotes={quotes} />
    : <Skeleton className="w-full flex-1" />;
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
                <DialogDescription>{target.page ? `Opened at ${formatPages(target.page, target.pageEnd ?? target.page)}` : "PDF"}</DialogDescription>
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
