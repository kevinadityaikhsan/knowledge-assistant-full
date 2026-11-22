"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { createContext, useCallback, useContext, useState } from "react";
import { toast } from "sonner";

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
import { api } from "@/lib/api";
import { formatPages } from "@/lib/format";
import { useMediaQuery } from "@/lib/use-media-query";
import { queryKeys } from "@/lib/query-keys";

interface ViewerTarget {
  documentId: string;
  filename: string;
  page?: number;
  pageEnd?: number;
}

const ViewerContext = createContext<(target: ViewerTarget) => void>(() => undefined);

/** Opens a document's PDF in a dialog at a page, from anywhere in the signed-in app. */
export function useDocumentViewer() {
  return useContext(ViewerContext);
}

function fileLink(documentId: string, page: number) {
  return api<{ url: string }>(`/documents/${documentId}/file-link?page=${page}`);
}

/**
 * Opens the PDF in a new tab. The tab opens synchronously on click, so popup blockers allow it,
 * and gets its short-lived URL once the API answers. A blocked tab leaves a button that opens the
 * link from a click of its own.
 */
async function openInNewTab(documentId: string, page: number) {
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

/** Touch devices use a native PDF viewer to avoid inconsistent iframe support. */
function ViewerBody({ target, touch }: { target: ViewerTarget; touch: boolean }) {
  const page = target.page ?? 1;
  const pages = target.page ? formatPages(page, target.pageEnd ?? page) : null;
  // File links expire after five minutes, so every opening fetches a fresh one.
  const link = useQuery({
    queryKey: queryKeys.fileLink(target.documentId, page),
    queryFn: () => fileLink(target.documentId, page),
    enabled: !touch,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });

  return (
    <>
      <DialogHeader className="flex-row items-start justify-between gap-3 pr-8">
        <div className="grid min-w-0 gap-1">
          <DialogTitle className="wrap-anywhere">{target.filename}</DialogTitle>
          <DialogDescription>
            {pages ? `${touch ? "Cited on" : "Opened at"} ${pages}` : "PDF"}
          </DialogDescription>
        </div>
        {!touch && (
          <Button size="sm" variant="outline" onClick={() => openInNewTab(target.documentId, page)}>
            <ExternalLink /> Open in new tab
          </Button>
        )}
      </DialogHeader>
      {touch ? (
        <div className="grid gap-3">
          <p className="text-sm text-muted-foreground">
            The PDF opens in this device&apos;s viewer.{pages && ` The cited text is on ${pages}.`}
          </p>
          <Button size="lg" onClick={() => openInNewTab(target.documentId, page)}>
            <ExternalLink /> Open PDF
          </Button>
        </div>
      ) : link.error ? (
        <Alert variant="destructive">
          <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
            {link.error.message}
            <Button size="sm" variant="outline" disabled={link.isFetching} onClick={() => void link.refetch()}>Try again</Button>
          </AlertDescription>
        </Alert>
      ) : link.data ? (
        <iframe src={link.data.url} title={target.filename} className="min-h-0 w-full flex-1 rounded-md border bg-muted" />
      ) : (
        <Skeleton className="w-full flex-1" />
      )}
    </>
  );
}

export function DocumentViewerProvider({ children }: { children: React.ReactNode }) {
  const [target, setTarget] = useState<ViewerTarget | null>(null);
  const [open, setOpen] = useState(false);
  const touch = useMediaQuery("(pointer: coarse)");
  const show = useCallback((next: ViewerTarget) => {
    setTarget(next);
    setOpen(true);
  }, []);

  return (
    <ViewerContext.Provider value={show}>
      {children}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className={touch ? "sm:max-w-md" : "flex h-[90dvh] flex-col sm:max-w-5xl"}>
          {target && <ViewerBody key={`${target.documentId}-${target.page}`} target={target} touch={touch} />}
        </DialogContent>
      </Dialog>
    </ViewerContext.Provider>
  );
}
