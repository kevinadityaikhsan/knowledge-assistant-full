"use client";

import { ArrowRight, Info, MessageSquareText } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { QueryError } from "@/components/query-error";
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { useMe } from "@/lib/auth";
import { useDocument } from "@/lib/documents";

// A few questions keep the card short, and the document's own page lists them all.
const SHOWN_QUESTIONS = 3;

/** A document's summary and the questions it answers, in a card over its page that leaves the page where it is. */
export function AboutDocument({ documentId, onAsk, onLeave }: {
  documentId: string;
  /** Asks a question in the open chat, where there is one. */
  onAsk?: (question: string) => void;
  /** Called before a link takes the reader to another page. */
  onLeave?: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger openOnHover delay={150}
        className="inline-flex items-center gap-1 rounded-md font-medium text-primary hover:underline focus-visible:outline-2 focus-visible:outline-ring pointer-coarse:py-1.5">
        <Info aria-hidden className="size-3.5" /> About this document
      </PopoverTrigger>
      <PopoverContent side="bottom" align="start" className="max-h-[min(28rem,70dvh)] w-96 max-w-[calc(100vw-2rem)] gap-3 overflow-y-auto text-sm">
        <PopoverTitle className="sr-only">About this document</PopoverTitle>
        <About documentId={documentId} onLeave={onLeave} onAsk={onAsk && ((question) => {
          setOpen(false);
          onAsk(question);
        })} />
      </PopoverContent>
    </Popover>
  );
}

function About({ documentId, onAsk, onLeave }: { documentId: string; onAsk?: (question: string) => void; onLeave?: () => void }) {
  const me = useMe();
  const query = useDocument(documentId);
  const document = query.data;
  if (query.error) return <QueryError error={query.error} retry={() => void query.refetch()} />;
  if (!document) return <Skeleton className="h-24" />;
  const language = me.data?.chat_language ?? "en";
  const questions = document.status === "indexed"
    ? (document.questions ?? []).slice(0, SHOWN_QUESTIONS).map((question) => (language === "id" ? question.id : question.en)) : [];
  const look = "flex w-full items-start gap-2 rounded-lg border bg-card px-3 py-2 text-left leading-snug transition-colors hover:border-primary/40 hover:bg-accent pointer-coarse:py-2.5";
  return (
    <>
      {document.summary && <p className="leading-relaxed text-foreground/85">{document.summary}</p>}
      {questions.length > 0 && <div className="grid gap-1.5">
        <h3 className="text-xs text-muted-foreground">Questions it answers</h3>
        <ul className="grid gap-1">
          {questions.map((question) => {
            const content = <><MessageSquareText aria-hidden className="mt-0.5 size-4 shrink-0 text-primary/70" />{question}</>;
            return (
              <li key={question}>
                {onAsk ? <button type="button" className={look} onClick={() => onAsk(question)}>{content}</button>
                  : <Link href={`/chat?${new URLSearchParams({ document: documentId, q: question })}`} onClick={onLeave} className={look}>{content}</Link>}
              </li>
            );
          })}
        </ul>
      </div>}
      <Link href={`/document/${documentId}`} onClick={onLeave}
        className="flex w-fit items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground hover:underline">
        Open the document&apos;s page <ArrowRight aria-hidden className="size-3" />
      </Link>
    </>
  );
}
