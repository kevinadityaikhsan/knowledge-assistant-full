"use client";

import { FileText } from "lucide-react";
import Link from "next/link";

import { useDocumentViewer } from "@/components/document-viewer";
import { TypeDot } from "@/features/graph/type-dot";
import type { EntityRef } from "@/lib/types";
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

/** A page of a document named beside it, which opens the PDF there. */
export function PageChip({ documentId, filename, page, quote }: { documentId: string; filename: string; page: number; quote?: string }) {
  const view = useDocumentViewer();
  return (
    <button type="button" onClick={() => view({ documentId, filename, page, quotes: quote ? [{ text: quote }] : undefined })} aria-label={`${filename}, page ${page}`}
      className="rounded-md bg-primary/10 px-1.5 py-0.5 text-xs font-medium text-primary transition-colors hover:bg-primary/20 pointer-coarse:px-2.5 pointer-coarse:py-1.5">
      p. {page}
    </button>
  );
}

/** The document and page a fact comes from, which opens the PDF there. */
export function SourceChip({ documentId, filename, page, quote }: { documentId: string; filename: string; page: number; quote?: string }) {
  const view = useDocumentViewer();
  return (
    <button type="button" onClick={() => view({ documentId, filename, page, quotes: quote ? [{ text: quote }] : undefined })}
      aria-label={`${filename}, page ${page}`} className="inline-flex max-w-full items-center gap-1 rounded-md bg-primary/10 px-1.5 py-0.5 text-xs font-medium text-primary transition-colors hover:bg-primary/20 pointer-coarse:py-1.5">
      <FileText aria-hidden className="size-3 shrink-0" />
      <span className="truncate">{filename}</span>
      <span className="shrink-0 border-l border-current/25 pl-1.5 tabular-nums">p. {page}</span>
    </button>
  );
}
