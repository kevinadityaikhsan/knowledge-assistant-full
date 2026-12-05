"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useState } from "react";
import { toast } from "sonner";

import { AboutDocument, AboutToggle } from "@/components/about-document";
import { PdfView } from "@/components/pdf-view";
import { SheetView } from "@/components/sheet-view";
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
import type { Proof, SheetExcerpt } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

export interface ViewerTarget {
  documentId: string;
  filename: string;
  page?: number;
  pageEnd?: number;
  /** Words of the page to mark on it. */
  quotes?: string[];
  /** An answer whose proof of a citation is marked, as one marker or every marker of a source, with the proofs when it has them. */
  proof?: { messageId: string; source: number; marker?: number; proofs?: Proof[] | null };
  /** The worksheet and its rows a citation shows in place of the page. */
  worksheet?: string;
  excerpts?: SheetExcerpt[];
  /** Asks a question in the chat the page was opened from. */
  ask?: (question: string) => void;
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

/** The proofs of one marker, or of every marker that cites the source. */
function ownProofs(proofs: Proof[], source: number, marker?: number): Proof[] {
  return marker === undefined ? proofs.filter((proof) => proof.source === source) : [proofs[marker]].filter((proof) => proof?.source === source);
}

/** A cited document where it is cited: a PDF at its page with its quotes marked, or worksheet rows with their proof marked. */
export function SourceView({ target }: { target: ViewerTarget }) {
  const { documentId, filename, page = 1, proof, worksheet, excerpts } = target;
  const found = useQuery({
    queryKey: queryKeys.messages.proof(proof?.messageId ?? ""),
    queryFn: () => post<{ proofs: Proof[] }>(`/messages/${proof!.messageId}/proof`),
    enabled: !!proof && !proof.proofs && !target.quotes,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });
  const proofs = proof?.proofs ?? found.data?.proofs;
  const own = useMemo(() => (proof && proofs ? ownProofs(proofs, proof.source, proof.marker) : []), [proof, proofs]);
  const quotes = useMemo(() => target.quotes ?? [...new Set(own.flatMap((each) => each.quotes))], [target.quotes, own]);
  const rows = useMemo(() => new Set(own.flatMap((each) => (each.rows ?? []).map((place) => place.join(":")))), [own]);
  const cells = useMemo(() => new Set(own.flatMap((each) => (each.cells ?? []).map((place) => place.join(":")))), [own]);
  // File links expire after five minutes, so a document not open yet asks for a fresh one.
  const link = useCallback(() => fileLink(documentId, page).then(({ url }) => url.split("#")[0]), [documentId, page]);
  if (excerpts?.length) return <SheetView title={filename} worksheet={worksheet ?? ""} excerpts={excerpts} rows={rows} cells={cells} waiting={found.isLoading} />;
  return <PdfView documentId={documentId} link={link} title={filename} page={page} quotes={quotes} waiting={found.isLoading} />;
}

export function DocumentViewerProvider({ children }: { children: React.ReactNode }) {
  const [target, setTarget] = useState<ViewerTarget | null>(null);
  const [open, setOpen] = useState(false);
  const [about, setAbout] = useState(false);
  const show = useCallback((next: ViewerTarget) => {
    setTarget(next);
    setAbout(false);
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
                  <span>{target.excerpts?.length ? target.worksheet : target.page ? `Opened at ${formatPages(target.page, target.pageEnd ?? target.page)}` : "PDF"}</span>
                  <AboutToggle open={about} onToggle={() => setAbout(!about)} />
                </DialogDescription>
              </div>
              <Button size="sm" variant="outline" aria-label="Open in new tab" onClick={() => openInNewTab(target.documentId, target.page ?? 1)}>
                <ExternalLink /> <span className="max-sm:sr-only">Open in new tab</span>
              </Button>
            </DialogHeader>
            {about && <AboutDocument documentId={target.documentId} className="max-h-[60%] shrink-0" onLeave={() => setOpen(false)}
              onAsk={target.ask && ((question) => { setOpen(false); target.ask?.(question); })} />}
            <SourceView target={target} />
          </>}
        </DialogContent>
      </Dialog>
    </ViewerContext.Provider>
  );
}
