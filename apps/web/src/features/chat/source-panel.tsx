"use client";

import { ExternalLink, X } from "lucide-react";
import { createContext, useEffect, useRef, useState } from "react";

import { AboutDocument, AboutToggle } from "@/components/about-document";
import { useReading } from "@/components/app-shell";
import { openInNewTab, SourceView, type ViewerTarget } from "@/components/document-viewer";
import { OriginalFile } from "@/features/documents/original-file";
import { Button } from "@/components/ui/button";
import { citationLocation } from "@/lib/format";
import type { Citation } from "@/lib/types";
import { useMediaQuery } from "@/lib/use-media-query";

/** Shows a cited page beside the chat, or null where there is no room for it. */
export const SourceContext = createContext<((source: Citation, target: ViewerTarget) => void) | null>(null);

/** The chat with the page that proves its answer next to it, on screens wide enough for both. */
export function SourceBeside({ children }: { children: React.ReactNode }) {
  const beside = useMediaQuery("(min-width: 900px)");
  const [source, setSource] = useState<{ citation: Citation; target: ViewerTarget } | null>(null);
  const close = useRef<HTMLButtonElement>(null);
  const opener = useRef<Element | null>(null);
  const shown = beside ? source?.citation : undefined;
  const [aboutFor, setAboutFor] = useState<string | null>(null);
  const about = !!shown && aboutFor === shown.document_id;

  useReading(!!shown);

  useEffect(() => { if (source) close.current?.focus(); }, [source]);

  function open(citation: Citation, target: ViewerTarget) {
    opener.current = document.activeElement;
    setSource({ citation, target });
  }
  function leave() {
    setSource(null);
    if (opener.current instanceof HTMLElement) opener.current.focus();
  }

  return (
    <SourceContext.Provider value={beside ? open : null}>
      <section data-alone={shown ? undefined : ""} className="group/chat flex min-h-0 min-w-0 flex-1 flex-col bg-card">{children}</section>
      {source && shown && (
        <aside aria-label={`Source: ${shown.filename}`} onKeyDown={(event) => { if (event.key === "Escape") leave(); }}
          className="flex w-[46%] max-w-3xl shrink-0 flex-col gap-3 border-l bg-sidebar p-3 duration-200 animate-in fade-in slide-in-from-right-4 motion-reduce:animate-none">
          <header className="flex items-start gap-1">
            <div className="grid min-w-0 flex-1 gap-0.5 pl-1">
              <h2 className="truncate text-sm font-semibold" title={shown.filename}>{shown.filename}</h2>
              <p className="flex flex-wrap items-baseline gap-x-4 text-xs text-muted-foreground">
                <span>{citationLocation(shown)}</span>
                <AboutToggle open={about} onToggle={() => setAboutFor(about ? null : shown.document_id)} />
              </p>
            </div>
            <Button variant="ghost" size="icon" aria-label="Open in new tab" onClick={() => openInNewTab(shown.document_id, shown.page_start)}><ExternalLink /></Button>
            <Button ref={close} variant="ghost" size="icon" aria-label="Close the source" onClick={leave}><X /></Button>
          </header>
          {about && <AboutDocument documentId={shown.document_id} className="max-h-[60%] shrink-0"
            onAsk={source.target.ask && ((question) => { setAboutFor(null); source.target.ask?.(question); })} />}
          {shown.worksheet && shown.document_status !== "replaced" && <div className="px-1"><OriginalFile documentId={shown.document_id} filename={shown.filename} /></div>}
          <SourceView key={`${shown.document_id}-${shown.page_start}`} target={source.target} />
        </aside>
      )}
    </SourceContext.Provider>
  );
}
