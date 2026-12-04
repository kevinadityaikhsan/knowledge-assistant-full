"use client";

import { useQueries } from "@tanstack/react-query";
import { ArrowUpRight, FileText } from "lucide-react";
import Link from "next/link";

import { api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import type { KnowledgeDocument, SpaceId, SpaceOverview } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

const SHOWN = 4;

/** Questions taken from each space in turn, so every chosen space gets a starting point. */
function interleave(lists: string[][]): string[] {
  const picked: string[] = [];
  for (let round = 0; picked.length < SHOWN && lists.some((list) => round < list.length); round++) {
    for (const list of lists) if (round < list.length && picked.length < SHOWN) picked.push(list[round]);
  }
  return picked;
}

/** Questions the chosen documents can answer, which start a chat when picked. */
export function StartPoints({ spaces, scope, onAsk }: {
  spaces: SpaceId[];
  /** The documents the chat is limited to, or null for the whole of the spaces. */
  scope: KnowledgeDocument[] | null;
  onAsk: (question: string) => void;
}) {
  const language = useMe().data?.chat_language ?? "en";
  const overviews = useQueries({
    queries: spaces.slice(0, SHOWN).map((space) => ({
      queryKey: queryKeys.knowledge.overview(space),
      queryFn: () => api<SpaceOverview>(`/spaces/${space}/overview`),
      enabled: scope === null,
    })),
  });
  const questions = interleave(scope
    ? scope.map((doc) => (doc.questions ?? []).map((question) => (language === "id" ? question.id : question.en)))
    : overviews.map((overview) => overview.data?.questions ?? []));
  const single = scope?.length === 1 ? scope[0] : null;

  return <>
    {single?.summary && (
      <section aria-label="This document" className="grid grid-cols-[minmax(0,1fr)] gap-1 px-3 text-sm">
        <Link href={`/document/${single.id}`} className="flex min-w-0 items-center gap-2 font-medium hover:underline">
          <FileText aria-hidden className="size-4 shrink-0 text-muted-foreground" /><span className="truncate">{single.filename}</span>
        </Link>
        <p className="line-clamp-4 leading-relaxed text-muted-foreground">{single.summary}</p>
      </section>
    )}
    {questions.length > 0 && (
      <section aria-label="Try asking">
        <h2 className="px-3 pb-1 text-sm text-muted-foreground">Try asking</h2>
        <ul className="grid">
          {questions.map((question) => (
            <li key={question} className="grid border-b last:border-0">
              <button type="button" onClick={() => onAsk(question)}
                className="group flex items-center gap-3 rounded-lg px-3 py-3 text-left leading-snug transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring">
                <span className="min-w-0 flex-1">{question}</span>
                <ArrowUpRight aria-hidden className="size-4 shrink-0 text-muted-foreground transition-colors group-hover:text-primary" />
              </button>
            </li>
          ))}
        </ul>
      </section>
    )}
  </>;
}
