"use client";

import { FileText, TriangleAlert } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { useDocumentViewer } from "@/components/document-viewer";
import { TypeDot } from "@/features/graph/type-dot";
import { formatPlace, unconfirmedNotice } from "@/lib/format";
import type { EntityRef, Fact, Place, Quote } from "@/lib/types";
import { cn } from "@/lib/utils";

const CHIP = "inline-flex max-w-full items-center gap-1.5 rounded-full border bg-card px-2 py-0.5 text-xs font-medium transition-colors hover:border-primary/40 hover:bg-accent pointer-coarse:py-1.5";

/** An entity as a pill that opens it: in this page's graph with `onOpen`, or at `href`. */
export function EntityChip({ entity, onOpen, href, className }: {
  entity: EntityRef;
  onOpen?: (id: string) => void;
  href?: string;
  className?: string;
}) {
  const content = (
    <>
      <TypeDot type={entity.type} />
      <span className="truncate">{entity.name}</span>
    </>
  );
  if (href) return <Link href={href} className={cn(CHIP, className)}>{content}</Link>;
  return (
    <button type="button" onClick={() => onOpen?.(entity.id)} className={cn(CHIP, className)}>
      {content}
    </button>
  );
}

function described(place: Place): string {
  return place.worksheet ? `worksheet ${place.worksheet}` : `page ${place.page}`;
}

/** A page or worksheet of a document named beside it, which opens the document there. */
export function PageChip({ documentId, filename, place, quotes }: { documentId: string; filename: string; place: Place; quotes?: Quote[] }) {
  const view = useDocumentViewer();
  return (
    <button type="button" onClick={() => view({ documentId, filename, page: place.page, quotes })} aria-label={`${filename}, ${described(place)}`}
      className="inline-flex max-w-full gap-1 rounded-md bg-primary/10 px-1.5 py-0.5 text-xs font-medium text-primary transition-colors hover:bg-primary/20 pointer-coarse:px-2.5 pointer-coarse:py-1.5">
      <span className="shrink-0">{formatPlace(place)}</span>
    </button>
  );
}

/** The document and page or worksheet a fact comes from, which opens the document there. */
export function SourceChip({ documentId, filename, place, quotes }: { documentId: string; filename: string; place: Place; quotes?: Quote[] }) {
  const view = useDocumentViewer();
  return (
    <button type="button" onClick={() => view({ documentId, filename, page: place.page, quotes })}
      aria-label={`${filename}, ${described(place)}`} className="inline-flex max-w-full items-center gap-1 rounded-md bg-primary/10 px-1.5 py-0.5 text-xs font-medium text-primary transition-colors hover:bg-primary/20 pointer-coarse:py-1.5">
      <FileText aria-hidden className="size-3 shrink-0" />
      <span className="truncate">{filename}</span>
      <span className="shrink-0 border-l border-current/25 pl-1.5 tabular-nums">{formatPlace(place)}</span>
    </button>
  );
}

/** Where a fact comes from: the titles over its table cells, the words of it nothing confirmed, and the chip that opens it. */
export function FactSource({ fact, inDocument = false, children }: { fact: Fact; inDocument?: boolean; children?: ReactNode }) {
  const view = useDocumentViewer();
  const open = (page: number) => view({ documentId: fact.document_id, filename: fact.filename, page, quotes: fact.quotes });
  const unconfirmed = [...new Set(fact.quotes.filter((quote) => quote.unconfirmed).map((quote) => quote.text))];
  const chip = inDocument
    ? <PageChip documentId={fact.document_id} filename={fact.filename} place={fact} quotes={fact.quotes} />
    : <SourceChip documentId={fact.document_id} filename={fact.filename} place={fact} quotes={fact.quotes} />;
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] justify-items-start gap-1.5">
      {fact.titles.length > 0 && <p className="text-xs text-muted-foreground wrap-anywhere"><span className="sr-only">Table titles: </span>{fact.titles.join(" · ")}</p>}
      {unconfirmed.length > 0 && (
        <button type="button" onClick={() => open(fact.page)}
          className="flex items-start gap-1.5 rounded-md px-1.5 py-1 text-left text-xs leading-snug text-amber-800 transition-colors hover:bg-muted dark:text-amber-200 pointer-coarse:min-h-11">
          <TriangleAlert aria-hidden className="mt-px size-3.5 shrink-0" />
          <span className="line-clamp-3 min-w-0 wrap-anywhere">{unconfirmedNotice(fact.page, fact.filename, unconfirmed)}</span>
        </button>
      )}
      <div className="flex max-w-full flex-wrap items-center gap-1.5">{chip}{children}</div>
    </div>
  );
}
