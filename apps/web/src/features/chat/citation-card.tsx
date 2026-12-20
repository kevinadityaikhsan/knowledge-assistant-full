"use client";

import { FileText } from "lucide-react";
import { toast } from "sonner";
import { createContext, useContext, useRef, useState } from "react";

import { useDocumentViewer } from "@/components/document-viewer";
import { SourceContext } from "@/features/chat/source-panel";
import { OriginalFile } from "@/features/documents/original-file";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useShownNumber } from "@/lib/citation-numbers";
import { citationLocation, excelReference, plainWords, sheetRanges } from "@/lib/format";
import type { Citation, Proof } from "@/lib/types";

const STATUS_NOTES: Partial<Record<Citation["document_status"], string>> = {
  replaced: "A newer version replaced this document.",
  inactive: "This document is switched off for answers.",
  deleted: "This document was deleted.",
};

async function copyReference(reference: string) {
  try {
    await navigator.clipboard.writeText(reference);
    toast.success(`Copied ${reference}`);
  } catch {
    toast.error("The cell reference couldn't be copied.");
  }
}

/** Where in its worksheet a citation read, each range copied on click with its sheet name for Excel's Go To. */
function SheetReference({ worksheet, citation }: { worksheet: string; citation: Citation }) {
  // A query that names no cells read more of its table than a reference can list.
  const whole = citation.cells?.length === 0;
  return (
    <p className="flex flex-wrap items-center gap-1 text-muted-foreground">
      <span className="wrap-anywhere">{worksheet}:{whole && " worked out from"}</span>
      {sheetRanges(citation).map((range) => {
        const reference = excelReference(worksheet, range);
        return <button key={range} type="button" title={`Copy ${reference}`} aria-label={`Copy ${reference}`} onClick={() => void copyReference(reference)}
          className="cursor-copy rounded-md border bg-background px-1.5 py-0.5 font-mono text-foreground transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring motion-reduce:transition-none">{range}</button>;
      })}
    </p>
  );
}

/** The answer whose sources are shown, with the proof of each marker once it is found. */
export const AnswerContext = createContext<{ messageId: string; proofs: Proof[] | null; ask?: (question: string) => void } | null>(null);

/** A source card opening its page, or a preview for grouped and deleted sources. */
export function CitationCard({ citation, marker, additional = [], previewOnClick = false, numbered = true, label, className, children }: {
  citation: Citation;
  /** The marker's place among the answer's markers, or every marker of the source without it. */
  marker?: number;
  additional?: Citation[];
  previewOnClick?: boolean;
  /** Whether the source has its number in an answer, which a page still being read has not. */
  numbered?: boolean;
  label?: string;
  className: string;
  children: React.ReactNode;
}) {
  const view = useDocumentViewer();
  const showBeside = useContext(SourceContext);
  const answer = useContext(AnswerContext);
  const shown = useShownNumber();
  const [open, setOpen] = useState(false);
  // A card the reader opened by pressing stays open until dismissed, wherever the pointer moves.
  const pressed = useRef(false);
  const sources = [citation, ...additional];
  function openPage(source: Citation) {
    if (source.document_status === "deleted") return;
    pressed.current = false;
    setOpen(false);
    const target = {
      documentId: source.document_id, filename: source.filename, page: source.page_start, pageEnd: source.page_end,
      proof: answer ? { messageId: answer.messageId, source: source.n, marker, proofs: answer.proofs } : undefined,
      ask: answer?.ask,
    };
    if (showBeside) showBeside(source, target);
    else view(target);
  }
  return (
    <Popover open={open}
      onOpenChange={(next, details) => {
        // A worksheet has no page to open, so its card shows where in the workbook the answer read.
        if (!previewOnClick && !citation.worksheet && citation.document_status !== "deleted" && details.reason === "trigger-press") {
          details.cancel();
          openPage(citation);
        } else if (next || !pressed.current || details.reason !== "trigger-hover") {
          pressed.current = next && details.reason !== "trigger-hover";
          setOpen(next);
        } else details.cancel();
      }}>
      <PopoverTrigger openOnHover delay={200} closeDelay={100}
        aria-label={label ?? `Source ${shown(citation.n)}: ${citation.filename}, ${citationLocation(citation)}${STATUS_NOTES[citation.document_status] ? `. ${STATUS_NOTES[citation.document_status]}` : ""}`}
        render={<button type="button" className={`${className} cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring`} />}>
        {children}
      </PopoverTrigger>
      <PopoverContent side="top" className="max-h-[min(28rem,80vh)] w-80 max-w-[calc(100vw-2rem)] gap-3 overflow-y-auto text-xs">
        {sources.map((source) => <div key={source.n} className="grid gap-2 border-b pb-3 last:border-0 last:pb-0">
          <p className="flex items-start gap-1.5 font-medium">
            <FileText aria-hidden className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
            {numbered && <span className="shrink-0 text-primary">[{shown(source.n)}]</span>}
            <span className="min-w-0 flex-1 wrap-anywhere">{source.filename}</span>
            {!source.worksheet && <span className="shrink-0 whitespace-nowrap text-muted-foreground">{citationLocation(source)}</span>}
          </p>
          {source.worksheet && <SheetReference worksheet={source.worksheet} citation={source} />}
          {source.document_status === "deleted" && <blockquote className="line-clamp-4 border-l-2 pl-2 leading-relaxed text-muted-foreground">{plainWords(source.snippet)}…</blockquote>}
          {STATUS_NOTES[source.document_status] && (
            <p className="text-amber-700 dark:text-amber-300">{STATUS_NOTES[source.document_status]}</p>
          )}
          {source.document_status !== "deleted" && (
            <div className="flex flex-wrap items-center gap-2">
              {!source.worksheet && <Button size="sm" variant="soft" className="min-h-11 w-fit" aria-label={previewOnClick ? `Open source ${shown(source.n)}, ${citationLocation(source)}` : undefined} onClick={() => openPage(source)}>Open the page</Button>}
              {source.worksheet && source.document_status !== "replaced" && <OriginalFile documentId={source.document_id} filename={source.filename} />}
            </div>
          )}
        </div>)}
      </PopoverContent>
    </Popover>
  );
}
