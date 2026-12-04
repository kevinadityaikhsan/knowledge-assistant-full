"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";

import { EntityChip, SourceChip } from "@/features/graph/chips";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import type { EntityRef, Fact, SpaceId } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

const PAGE = 100;

/** The kinds of fact a reader looks for, each made of the relations that state it. */
const KINDS = [
  { id: "duties", label: "Who does what", predicates: ["responsible_for", "approves"] },
  { id: "requirements", label: "Requirements", predicates: ["requires", "has_deadline", "has_limit"] },
  { id: "figures", label: "Figures", predicates: ["has_value"] },
  { id: "definitions", label: "Definitions", predicates: ["defined_as"] },
  { id: "links", label: "How things connect", predicates: ["applies_to", "uses", "part_of", "related_to"] },
];

export function FactSearch({ value, onChange, className }: { value: string; onChange: (value: string) => void; className?: string }) {
  return (
    <div className={cn("relative", className)}>
      <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
      <Input type="search" aria-label="Search facts" placeholder="Search what the documents say…" value={value} maxLength={100}
        onChange={(event) => onChange(event.target.value)} className="pl-8" />
    </div>
  );
}

/** Neighbouring facts about the same thing, under one heading. */
function bySubject(facts: Fact[]): { subject: EntityRef; facts: Fact[] }[] {
  const groups: { subject: EntityRef; facts: Fact[] }[] = [];
  for (const fact of facts) {
    const last = groups.at(-1);
    if (last?.subject.id === fact.subject.id) last.facts.push(fact);
    else groups.push({ subject: fact.subject, facts: [fact] });
  }
  return groups;
}

/** What the documents state, by what each fact is about, narrowed by kind, words or one document. */
export function FactList({ spaceId, documentId, kind, words, onKind, onOpen }: {
  spaceId: SpaceId;
  documentId: string | null;
  kind: string | null;
  words: string;
  onKind: (kind: string | null) => void;
  onOpen: (entityId: string) => void;
}) {
  const counts = useQuery({
    queryKey: queryKeys.knowledge.facts(spaceId, "counts", documentId),
    queryFn: () => api<Record<string, number>>(`/spaces/${spaceId}/facts/counts${documentId ? `?document_id=${documentId}` : ""}`),
  });
  const kinds = KINDS.map((item) => ({ ...item, count: item.predicates.reduce((sum, name) => sum + (counts.data?.[name] ?? 0), 0) })).filter((item) => item.count > 0);
  const chosen = kinds.find((item) => item.id === kind);
  const search = words.trim();
  const query = useInfiniteQuery({
    queryKey: queryKeys.knowledge.facts(spaceId, `${chosen?.id ?? "all"}:${search}`, documentId),
    queryFn: ({ pageParam, signal }) => {
      const params = new URLSearchParams([...(chosen?.predicates ?? []).map((name) => ["predicate", name]), ["limit", String(PAGE)]]);
      if (documentId) params.set("document_id", documentId);
      if (search) params.set("q", search);
      else params.set("skip", String(pageParam));
      return api<Fact[]>(`/spaces/${spaceId}/facts?${params}`, { signal });
    },
    initialPageParam: 0,
    // A search returns its best matches at once.
    getNextPageParam: (page, pages) => !search && page.length === PAGE ? pages.length * PAGE : undefined,
    enabled: !!counts.data,
  });
  const facts = query.data?.pages.flat() ?? [];
  const error = counts.error ?? query.error;

  return (
    <div className="absolute inset-0 overflow-y-auto">
      <div className="mx-auto max-w-5xl px-4 pb-8 sm:px-6">
        <div role="group" aria-label="Kinds of fact" className="flex flex-wrap gap-1.5 py-4">
          {[{ id: null, label: "All", count: kinds.reduce((sum, item) => sum + item.count, 0) }, ...kinds].map((item) => {
            const on = (chosen?.id ?? null) === item.id;
            return (
              <button key={item.label} type="button" aria-pressed={on} onClick={() => onKind(item.id)}
                className={cn("flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-sm transition-colors hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none pointer-coarse:py-2.5",
                  on && "border-primary bg-primary text-primary-foreground hover:bg-primary/90")}>
                {item.label} <span className={cn("text-xs tabular-nums", on ? "opacity-80" : "text-muted-foreground")}>{item.count.toLocaleString("en-US")}</span>
              </button>
            );
          })}
        </div>
        {error && <QueryError error={error} retry={() => void (counts.error ? counts.refetch() : query.refetch())} />}
        {!error && (counts.isLoading || query.isLoading) && <div className="grid gap-2">{[0, 1, 2].map((key) => <Skeleton key={key} className="h-20" />)}</div>}
        {query.isSuccess && !facts.length && <p className="py-10 text-center text-sm text-muted-foreground">
          {search ? "The documents state nothing that matches." : "No facts yet. They appear once documents in this space are indexed."}
        </p>}
        {bySubject(facts).map(({ subject, facts: own }) => (
          <section key={own[0].id} aria-label={subject.name} className="grid gap-x-6 gap-y-2 border-t py-4 sm:grid-cols-[11rem_minmax(0,1fr)]">
            <h2 className="min-w-0 sm:sticky sm:top-3 sm:self-start"><EntityChip entity={subject} onOpen={onOpen} className="text-sm" /></h2>
            <ul className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4">
              {own.map((fact) => (
                <li key={fact.id} className="grid min-w-0 grid-cols-[minmax(0,1fr)] justify-items-start gap-1.5">
                  <p className="leading-relaxed text-pretty">{fact.statement}</p>
                  <SourceChip documentId={fact.document_id} filename={fact.filename} page={fact.page} quote={fact.quote} />
                </li>
              ))}
            </ul>
          </section>
        ))}
        {query.hasNextPage && <Button variant="outline" className="mx-auto mt-2 flex" disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
          {query.isFetchingNextPage ? "Loading…" : "Show more facts"}
        </Button>}
      </div>
    </div>
  );
}
