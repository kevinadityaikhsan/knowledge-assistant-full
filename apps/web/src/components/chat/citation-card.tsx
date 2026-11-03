"use client";

import { FileText } from "lucide-react";

import { useDocumentViewer } from "@/components/document-viewer";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { formatPages } from "@/lib/format";
import type { Citation } from "@/lib/types";

// Passages are stored as Markdown; the card shows their words without the markup.
const MARKUP = /[#*_|>`]+|-{3,}/g;

const STATUS_NOTES: Partial<Record<Citation["document_status"], string>> = {
  replaced: "A newer version replaced this document.",
  inactive: "This document is switched off for answers.",
  deleted: "This document was deleted.",
};

/** A citation that previews its passage: on hover with a mouse, where a click opens the page,
 * and on tap on touch screens, where the card offers the page. */
export function CitationCard({ citation, className, children }: {
  citation: Citation;
  className: string;
  children: React.ReactNode;
}) {
  const view = useDocumentViewer();
  const gone = citation.document_status === "deleted";
  const target = {
    documentId: citation.document_id,
    filename: citation.filename,
    page: citation.page_start,
    pageEnd: citation.page_end,
  };
  return (
    <Popover
      onOpenChange={(_, details) => {
        if (details.reason === "trigger-press" && window.matchMedia("(pointer: fine)").matches) {
          details.cancel();
          if (!gone) view(target);
        }
      }}>
      <PopoverTrigger openOnHover delay={200} closeDelay={100}
        aria-label={`Source ${citation.n}: ${citation.filename}, ${formatPages(citation.page_start, citation.page_end)}`}
        render={<button type="button" className={className} />}>
        {children}
      </PopoverTrigger>
      <PopoverContent side="top" className="w-80 gap-2 text-xs">
        <p className="flex items-center gap-1.5 font-medium">
          <FileText aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
          <span className="min-w-0 flex-1 truncate">{citation.filename}</span>
          <span className="shrink-0 text-muted-foreground">{formatPages(citation.page_start, citation.page_end)}</span>
        </p>
        <blockquote className="line-clamp-6 border-l-2 pl-2 leading-relaxed text-muted-foreground">{citation.snippet.replace(MARKUP, " ").replace(/\s+/g, " ").trim()}…</blockquote>
        {STATUS_NOTES[citation.document_status] && (
          <p className="text-amber-700 dark:text-amber-300">{STATUS_NOTES[citation.document_status]}</p>
        )}
        {!gone && (
          <Button size="sm" variant="soft" className="w-fit" onClick={() => view(target)}>Open the page</Button>
        )}
      </PopoverContent>
    </Popover>
  );
}
