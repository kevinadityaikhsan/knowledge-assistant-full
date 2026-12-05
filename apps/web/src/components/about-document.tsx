"use client";

import { ArrowRight, ChevronDown, CornerDownRight, Info } from "lucide-react";
import Link from "next/link";

import { QueryError } from "@/components/query-error";
import { Skeleton } from "@/components/ui/skeleton";
import { useMe } from "@/lib/auth";
import { useDocument } from "@/lib/documents";
import { cn } from "@/lib/utils";

// A few questions keep the page in view, and the document's own page lists them all.
const SHOWN_QUESTIONS = 3;

/** The control that opens a document's summary and questions above its page. */
export function AboutToggle({ open, onToggle, className }: { open: boolean; onToggle: () => void; className?: string }) {
  return (
    <button type="button" aria-expanded={open} onClick={onToggle}
      className={cn("inline-flex items-center gap-1 rounded-md font-medium text-primary hover:underline focus-visible:outline-2 focus-visible:outline-ring pointer-coarse:py-1.5", className)}>
      <Info aria-hidden className="size-3.5" /> About this document
      <ChevronDown aria-hidden className={cn("size-3.5 transition-transform motion-reduce:transition-none", open && "rotate-180")} />
    </button>
  );
}

/** What a document is about and the questions it answers, asked in the open chat when there is one. */
export function AboutDocument({ documentId, onAsk, onLeave, className }: {
  documentId: string;
  onAsk?: (question: string) => void;
  /** Called before a link takes the reader to another page. */
  onLeave?: () => void;
  className?: string;
}) {
  const me = useMe();
  const query = useDocument(documentId);
  const document = query.data;
  const language = me.data?.chat_language ?? "en";
  const questions = document?.status === "indexed" ? (document.questions ?? []).slice(0, SHOWN_QUESTIONS).map((question) => (language === "id" ? question.id : question.en)) : [];
  const ask = (question: string) => `/chat?${new URLSearchParams({ document: documentId, q: question })}`;

  return (
    <section aria-label="About this document" className={cn("grid content-start gap-3 overflow-y-auto rounded-lg border bg-card p-3 text-sm", className)}>
      {query.error ? <QueryError error={query.error} retry={() => void query.refetch()} />
        : !document ? <Skeleton className="h-20" />
          : <>
            {document.summary && <p className="leading-relaxed text-foreground/85">{document.summary}</p>}
            {questions.length > 0 && <div className="grid gap-1">
              <h3 className="text-xs text-muted-foreground">Questions it answers</h3>
              <ul className="-mx-2 grid">
                {questions.map((question) => {
                  const look = "flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-muted";
                  const content = <><CornerDownRight aria-hidden className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />{question}</>;
                  return (
                    <li key={question}>
                      {onAsk ? <button type="button" className={look} onClick={() => onAsk(question)}>{content}</button>
                        : <Link href={ask(question)} onClick={onLeave} className={look}>{content}</Link>}
                    </li>
                  );
                })}
              </ul>
            </div>}
            <Link href={`/document/${documentId}`} onClick={onLeave}
              className="flex w-fit items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground hover:underline">
              Open the document&apos;s page <ArrowRight aria-hidden className="size-3" />
            </Link>
          </>}
    </section>
  );
}
