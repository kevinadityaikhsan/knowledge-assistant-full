"use client";

import { ExternalLink, X } from "lucide-react";
import { createContext, useEffect, useRef, useState } from "react";

import { openInNewTab, PdfPage } from "@/components/document-viewer";
import { OriginalFile } from "@/features/documents/original-file";
import { Button } from "@/components/ui/button";
import { citationLocation } from "@/lib/format";
import type { Citation } from "@/lib/types";
import { useMediaQuery } from "@/lib/use-media-query";

/** Shows a cited page beside the chat, or null where there is no room for it. */
export const SourceContext = createContext<((source: Citation) => void) | null>(null);

/** The chat with the page that proves its answer next to it, on screens wide enough for both. */
export function SourceBeside({ children }: { children: React.ReactNode }) {
  const beside = useMediaQuery("(min-width: 1280px) and (pointer: fine)");
  const [source, setSource] = useState<Citation | null>(null);
  const close = useRef<HTMLButtonElement>(null);
  const opener = useRef<Element | null>(null);
  const shown = beside ? source : null;

  useEffect(() => { if (shown) close.current?.focus(); }, [shown]);

  function open(next: Citation) {
    opener.current = document.activeElement;
    setSource(next);
  }
  function leave() {
    setSource(null);
    if (opener.current instanceof HTMLElement) opener.current.focus();
  }

  return (
    <SourceContext.Provider value={beside ? open : null}>
      <section data-alone={shown ? undefined : ""} className="group/chat flex min-h-0 min-w-0 flex-1 flex-col bg-card">{children}</section>
      {shown && (
        <aside aria-label={`Source: ${shown.filename}`} onKeyDown={(event) => { if (event.key === "Escape") leave(); }}
          className="flex w-[46%] max-w-3xl shrink-0 flex-col gap-3 border-l bg-sidebar p-3 duration-200 animate-in fade-in slide-in-from-right-4 motion-reduce:animate-none">
          <header className="flex items-start gap-1">
            <div className="grid min-w-0 flex-1 gap-0.5 pl-1">
              <h2 className="truncate text-sm font-semibold" title={shown.filename}>{shown.filename}</h2>
              <p className="text-xs text-muted-foreground">{citationLocation(shown)}</p>
            </div>
            <Button variant="ghost" size="icon" aria-label="Open in new tab" title="Open in new tab" onClick={() => openInNewTab(shown.document_id, shown.page_start)}><ExternalLink /></Button>
            <Button ref={close} variant="ghost" size="icon" aria-label="Close the source" title="Close" onClick={leave}><X /></Button>
          </header>
          {shown.worksheet && shown.document_status !== "replaced" && <div className="px-1"><OriginalFile documentId={shown.document_id} filename={shown.filename} /></div>}
          <PdfPage key={`${shown.document_id}-${shown.page_start}`} documentId={shown.document_id} filename={shown.filename} page={shown.page_start} view="&toolbar=0&navpanes=0&view=FitH" />
        </aside>
      )}
    </SourceContext.Provider>
  );
}
