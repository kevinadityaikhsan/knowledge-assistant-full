"use client";

import { FileText } from "lucide-react";
import { createContext, useContext, useState } from "react";

import { useDocumentViewer } from "@/components/document-viewer";
import { SourceContext } from "@/features/chat/source-panel";
import { OriginalFile } from "@/features/documents/original-file";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import type { Claim } from "@/lib/claims";
import { citationLocation, plainWords } from "@/lib/format";
import type { Citation } from "@/lib/types";

const STATUS_NOTES: Partial<Record<Citation["document_status"], string>> = {
  replaced: "A newer version replaced this document.",
  inactive: "This document is switched off for answers.",
  deleted: "This document was deleted.",
};

/** The answer whose sources are shown, with the words each of its markers stands for. */
export const AnswerContext = createContext<{ messageId: string; claims: Claim[] } | null>(null);

/** A source card opening its page, or a preview for grouped and deleted sources. */
export function CitationCard({ citation, marker, additional = [], previewOnClick = false, label, className, children }: {
  citation: Citation;
  /** The marker's place among the answer's markers, or every marker of the source without it. */
  marker?: number;
  additional?: Citation[];
  previewOnClick?: boolean;
  label?: string;
  className: string;
  children: React.ReactNode;
}) {
  const view = useDocumentViewer();
  const showBeside = useContext(SourceContext);
  const answer = useContext(AnswerContext);
  const [open, setOpen] = useState(false);
  const sources = [citation, ...additional];
  function openPage(source: Citation) {
    if (source.document_status === "deleted") return;
    setOpen(false);
    const claims = answer?.claims.filter((claim, index) => claim.text && claim.source === source.n && (marker === undefined || index === marker)) ?? [];
    const target = {
      documentId: source.document_id, filename: source.filename, page: source.page_start, pageEnd: source.page_end,
      proof: answer && claims.length ? { messageId: answer.messageId, source: source.n, claims: [...new Set(claims.map((claim) => claim.text))].slice(0, 20) } : undefined,
    };
    if (showBeside) showBeside(source, target);
    else view(target);
  }
  return (
    <Popover open={open}
      onOpenChange={(next, details) => {
        if (!previewOnClick && citation.document_status !== "deleted" && details.reason === "trigger-press") {
          details.cancel();
          openPage(citation);
        } else setOpen(next);
      }}>
      <PopoverTrigger openOnHover delay={200} closeDelay={100}
        aria-label={label ?? `Source ${citation.n}: ${citation.filename}, ${citationLocation(citation)}${STATUS_NOTES[citation.document_status] ? `. ${STATUS_NOTES[citation.document_status]}` : ""}`}
        render={<button type="button" className={`${className} cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring`} />}>
        {children}
      </PopoverTrigger>
      <PopoverContent side="top" className="max-h-[min(28rem,80vh)] w-80 max-w-[calc(100vw-2rem)] gap-3 overflow-y-auto text-xs">
        {sources.map((source) => <div key={source.n} className="grid gap-2 border-b pb-3 last:border-0 last:pb-0">
          <p className="flex items-start gap-1.5 font-medium">
            <FileText aria-hidden className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
            <span className="shrink-0 text-primary">[{source.n}]</span>
            <span className="min-w-0 flex-1 wrap-anywhere">{source.filename}</span>
            {!source.worksheet && <span className="shrink-0 whitespace-nowrap text-muted-foreground">{citationLocation(source)}</span>}
          </p>
          {source.worksheet && <p className="wrap-anywhere text-muted-foreground">{citationLocation(source)}</p>}
          {source.document_status === "deleted" && <blockquote className="line-clamp-4 border-l-2 pl-2 leading-relaxed text-muted-foreground">{plainWords(source.snippet)}…</blockquote>}
          {STATUS_NOTES[source.document_status] && (
            <p className="text-amber-700 dark:text-amber-300">{STATUS_NOTES[source.document_status]}</p>
          )}
          {source.document_status !== "deleted" && (
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="soft" className="min-h-11 w-fit" aria-label={previewOnClick ? `Open source ${source.n}, ${citationLocation(source)}` : undefined} onClick={() => openPage(source)}>{source.worksheet ? "PDF preview" : "Open the page"}</Button>
              {source.worksheet && source.document_status !== "replaced" && <OriginalFile documentId={source.document_id} filename={source.filename} />}
            </div>
          )}
        </div>)}
      </PopoverContent>
    </Popover>
  );
}
