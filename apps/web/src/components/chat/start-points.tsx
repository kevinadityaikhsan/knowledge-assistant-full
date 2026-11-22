"use client";

import { useQueries } from "@tanstack/react-query";
import { ArrowUpRight, FileText, Lightbulb, MessageSquare, MessageSquareText, Network } from "lucide-react";
import Link from "next/link";

import { SourceChip } from "@/components/graph/chips";
import { askAbout } from "@/components/graph/entity-search";
import { api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { useSpaceNames } from "@/lib/catalogs";
import type { KnowledgeDocument, SpaceId, SpaceOverview } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

const SHOWN = 2;

/** Questions taken from each space in turn, so every chosen space gets a starting point. */
function interleave(lists: string[][]): string[] {
  const picked: string[] = [];
  for (let round = 0; picked.length < SHOWN && lists.some((list) => round < list.length); round++) {
    for (const list of lists) if (round < list.length && picked.length < SHOWN) picked.push(list[round]);
  }
  return picked;
}

function Card({ children, label, className }: { children: React.ReactNode; label: string; className?: string }) {
  return (
    <section aria-label={label} className={cn("grid grid-cols-[minmax(0,1fr)] content-start gap-1.5 rounded-xl border bg-card p-3 text-sm", className)}>
      {children}
    </section>
  );
}

/** Ways into a new chat: what each space holds and a fact worth knowing, then two questions the
 * documents answer, next to the question box; for a chat limited to documents, their questions, with
 * the summary of a single one. Phones leave the spaces' summaries out, so it all fits one screen. */
export function StartPoints({ spaces, scope, onAsk }: {
  spaces: SpaceId[];
  /** The documents the chat is limited to; null for the whole of the spaces. */
  scope: KnowledgeDocument[] | null;
  onAsk: (question: string) => void;
}) {
  const names = useSpaceNames();
  const me = useMe();
  const language = me.data?.chat_language ?? "en";
  const overviews = useQueries({
    queries: spaces.map((space) => ({
      queryKey: queryKeys.knowledge.overview(space),
      queryFn: () => api<SpaceOverview>(`/spaces/${space}/overview`),
      enabled: scope === null,
    })),
  });
  const loaded = overviews.flatMap((query, index) => (query.data ? [{ space: spaces[index], ...query.data }] : []));
  const questions = scope
    ? interleave(scope.map((doc) => (doc.questions ?? []).map((question) => (language === "id" ? question.id : question.en))))
    : interleave(loaded.map((overview) => overview.questions));
  const single = scope?.length === 1 ? scope[0] : null;
  const factSpace = loaded.find((overview) => overview.fact);
  const fact = factSpace?.fact ?? null;

  return (
    <div className="grid gap-5">
      <div className="grid gap-3 sm:grid-cols-2">
        {scope ? (
          single && (
            <Card label="This document" className="sm:col-span-2">
              <p className="flex items-center gap-1.5 font-medium">
                <FileText aria-hidden className="size-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 truncate">{single.filename}</span>
              </p>
              {single.summary && <p className="line-clamp-4 text-xs leading-relaxed text-muted-foreground">{single.summary}</p>}
              <Link href={`/graph/${single.space_id}?document=${single.id}&view=map`}
                className="flex w-fit items-center gap-1 text-xs font-medium text-primary hover:underline">
                <Network aria-hidden className="size-3.5" /> Explore it in the graph
              </Link>
            </Card>
          )
        ) : (
          loaded.slice(0, fact ? 1 : 2).map((overview) => (
            <Card key={overview.space} label={`${names[overview.space] ?? overview.space} at a glance`} className="max-sm:hidden">
              <h2 className="flex items-center justify-between gap-2 text-xs font-medium text-muted-foreground">
                {names[overview.space] ?? overview.space} at a glance
                <Link href={`/graph/${overview.space}?view=map`} className="flex shrink-0 items-center gap-0.5 font-medium text-primary hover:underline">
                  Map <ArrowUpRight aria-hidden className="size-3.5" />
                </Link>
              </h2>
              <p className="text-sm">
                <span className="font-medium tabular-nums">{overview.documents.length}</span> documents ·{" "}
                <span className="font-medium tabular-nums">{overview.facts}</span> facts
              </p>
              <ul className="grid grid-cols-[minmax(0,1fr)] gap-0.5 text-xs text-muted-foreground">
                {overview.documents.slice(0, 3).map((doc) => (
                  <li key={doc.id} className="flex min-w-0 items-center gap-1.5">
                    <FileText aria-hidden className="size-3 shrink-0" />
                    <span className="truncate">{doc.filename}</span>
                  </li>
                ))}
              </ul>
            </Card>
          ))
        )}
        {fact && factSpace && !scope && (
          <Card label="Did you know?">
            <h2 className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
              <Lightbulb aria-hidden className="size-3.5 text-amber-500" /> Did you know?
            </h2>
            <p className="line-clamp-3 leading-snug" title={fact.statement}>{fact.statement}</p>
            <div className="flex min-w-0 items-center gap-1.5">
              <span className="min-w-0"><SourceChip documentId={fact.document_id} filename={fact.filename} page={fact.page} /></span>
              <button type="button" onClick={() => onAsk(askAbout(fact.subject.name, language))}
                className="ml-auto flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground">
                <MessageSquare aria-hidden className="size-3" /> Ask
              </button>
            </div>
          </Card>
        )}
      </div>
      {questions.length > 0 && (
        <section aria-label="Try asking" className="grid gap-2">
          <h2 className="text-xs font-medium text-muted-foreground">Try asking</h2>
          <ul className="grid gap-2 sm:grid-cols-2">
            {questions.map((question) => (
              <li key={question} className="grid">
                <button type="button" onClick={() => onAsk(question)}
                  className="flex items-start gap-2 rounded-xl border bg-card px-3.5 py-2.5 text-left text-sm leading-snug transition-colors hover:border-primary/40 hover:bg-accent">
                  <MessageSquareText aria-hidden className="mt-0.5 size-4 shrink-0 text-primary/70" />
                  {question}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
