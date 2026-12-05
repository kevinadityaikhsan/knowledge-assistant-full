"use client";

import { useQueries, useQuery } from "@tanstack/react-query";
import { ArrowRight, FileText, MessageSquare, Search } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { EntityChip, SourceChip } from "@/features/graph/chips";
import { chatAbout } from "@/features/graph/entity-search";
import { ExploreTabs } from "@/features/graph/explore-tabs";
import { TypeDot } from "@/features/graph/type-dot";
import { QueryError } from "@/components/query-error";
import { Tag } from "@/components/tag";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { DEFAULT_SPACE_ID, useSpaces, withDocuments } from "@/lib/catalogs";
import type { EntityMatch, Fact, SearchResults, Space, SpaceId, SpaceOverview } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

const WAIT_MS = 250;
const SHOWN_QUESTIONS = 3;

/** Where a topic is explored: its neighbours on the map and what each document says about it. */
export function topicHref(spaceId: SpaceId, entityId: string): string {
  return `/graph/${spaceId}?${new URLSearchParams({ entity: entityId, view: "map" })}`;
}

function Section({ title, count, children }: { title: string; count?: number; children: React.ReactNode }) {
  return (
    <section aria-label={title} className="grid min-w-0 content-start gap-3">
      <h2 className="flex items-baseline gap-2 font-semibold">
        {title} {count !== undefined && <span className="text-sm font-normal text-muted-foreground tabular-nums">{count}</span>}
      </h2>
      {children}
    </section>
  );
}

function FactRow({ fact }: { fact: Fact & { space_id: SpaceId } }) {
  return (
    <li className="grid min-w-0 grid-cols-[minmax(0,1fr)] justify-items-start gap-2 border-b py-3 last:border-0">
      <p className="leading-relaxed text-pretty">{fact.statement}</p>
      <div className="flex max-w-full flex-wrap items-center gap-2">
        <SourceChip documentId={fact.document_id} filename={fact.filename} page={fact.page} quote={fact.quote} />
        <EntityChip entity={fact.subject} href={topicHref(fact.space_id, fact.subject.id)} />
      </div>
    </li>
  );
}

function TopicRow({ topic, names }: { topic: EntityMatch & { space_id: SpaceId }; names: Record<string, string> }) {
  return (
    <li>
      <Link href={topicHref(topic.space_id, topic.id)} className="grid grid-cols-[auto_minmax(0,1fr)] items-baseline gap-x-2 rounded-md px-2 py-2 transition-colors hover:bg-muted">
        <TypeDot type={topic.type} />
        <span className="truncate font-medium">{topic.name}</span>
        <span className="col-start-2 truncate text-xs text-muted-foreground">
          {Object.keys(names).length > 1 ? names[topic.space_id] : topic.type}
        </span>
      </Link>
    </li>
  );
}

function DocumentRow({ document, names }: { document: SearchResults["documents"][number]; names: Record<string, string> }) {
  return (
    <li>
      <Link href={`/document/${document.id}`} className="grid gap-1 rounded-md px-2 py-2 transition-colors hover:bg-muted">
        <span className="flex min-w-0 items-center gap-2 font-medium">
          <FileText aria-hidden className="size-4 shrink-0 text-muted-foreground" /><span className="truncate">{document.filename}</span>
        </span>
        {document.summary && <span className="line-clamp-2 text-sm text-muted-foreground">{document.summary}</span>}
        {Object.keys(names).length > 1 && <span className="w-fit"><Tag>{names[document.space_id]}</Tag></span>}
      </Link>
    </li>
  );
}

/** What the documents say that matches the words, best first. */
function Results({ words, names }: { words: string; names: Record<string, string> }) {
  const found = useQuery({
    queryKey: queryKeys.knowledge.search(words),
    queryFn: ({ signal }) => api<SearchResults>(`/search?${new URLSearchParams({ q: words })}`, { signal }),
  });
  if (found.error) return <QueryError error={found.error} retry={() => void found.refetch()} />;
  if (!found.data) return <div className="grid gap-3">{[0, 1, 2].map((key) => <Skeleton key={key} className="h-16" />)}</div>;
  const { documents, topics, facts } = found.data;
  if (!documents.length && !topics.length && !facts.length) {
    return (
      <p className="py-8 text-center text-muted-foreground">
        Nothing in your documents matches “{words}”. <Link href={`/chat?${new URLSearchParams({ q: words })}`} className="font-medium text-foreground underline underline-offset-4">Ask in chat</Link>
      </p>
    );
  }
  return (
    <div className="grid min-w-0 gap-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <Section title="What the documents say" count={facts.length}>
        {facts.length ? <ul className="grid min-w-0">{facts.map((fact) => <FactRow key={fact.id} fact={fact} />)}</ul>
          : <p className="text-sm text-muted-foreground">No single statement matches. Try the documents and topics.</p>}
      </Section>
      <div className="grid min-w-0 content-start gap-8">
        {documents.length > 0 && <Section title="Documents" count={documents.length}>
          <ul className="-mx-2 grid min-w-0">{documents.map((document) => <DocumentRow key={document.id} document={document} names={names} />)}</ul>
        </Section>}
        {topics.length > 0 && <Section title="Topics" count={topics.length}>
          <ul className="-mx-2 grid min-w-0">{topics.map((topic) => <TopicRow key={`${topic.space_id}:${topic.id}`} topic={topic} names={names} />)}</ul>
        </Section>}
      </div>
    </div>
  );
}

/** A space's documents, the topics several of them share, and questions they answer. */
function SpaceShelf({ space, overview }: { space: Space; overview: SpaceOverview | undefined }) {
  return (
    <section aria-label={space.name} className="grid min-w-0 gap-4 border-t pt-6">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 className="text-lg font-semibold">{space.name}</h2>
        <Link href={`/graph/${space.id}?view=map`} className="flex items-center gap-1 text-sm font-medium text-primary hover:underline">
          See how its documents connect <ArrowRight aria-hidden className="size-3.5" />
        </Link>
      </div>
      {!overview ? <Skeleton className="h-32" /> : <div className="grid min-w-0 gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <ul className="grid min-w-0 gap-3 sm:grid-cols-2">
          {overview.documents.map((document) => (
            <li key={document.id} className="min-w-0">
              <Link href={`/document/${document.id}`} className="grid h-full content-start gap-1.5 rounded-lg border bg-card p-3 transition-colors hover:border-primary/40">
                <span className="flex min-w-0 items-start gap-2 font-medium leading-snug">
                  <FileText aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" /><span className="line-clamp-2">{document.filename}</span>
                </span>
                {document.summary && <span className="line-clamp-3 text-sm text-muted-foreground">{document.summary}</span>}
              </Link>
            </li>
          ))}
        </ul>
        <div className="grid min-w-0 content-start gap-6">
          {overview.shared.length > 0 && <div className="grid gap-2">
            <h3 className="text-sm text-muted-foreground">In more than one document</h3>
            <div className="flex flex-wrap gap-1.5">
              {overview.shared.map((entity) => <EntityChip key={entity.id} entity={entity} href={topicHref(space.id, entity.id)} />)}
            </div>
          </div>}
          {overview.questions.length > 0 && <div className="grid gap-1">
            <h3 className="text-sm text-muted-foreground">Questions they answer</h3>
            <ul className="grid">
              {overview.questions.slice(0, SHOWN_QUESTIONS).map((question) => (
                <li key={question}>
                  <Link href={chatAbout(space.id, question)} className="-mx-2 flex items-start gap-2 rounded-md px-2 py-1.5 text-sm transition-colors hover:bg-muted">
                    <MessageSquare aria-hidden className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />{question}
                  </Link>
                </li>
              ))}
            </ul>
          </div>}
        </div>
      </div>}
    </section>
  );
}

/** Finding what the documents say and where: a search first, and each space's documents below it. */
export function ExplorePage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const spaces = useSpaces();
  const shown = withDocuments(spaces.data);
  const names = Object.fromEntries(shown.map(({ id, name }) => [id, name]));
  // The map and facts open on the first space with documents.
  const first = shown[0]?.id ?? DEFAULT_SPACE_ID;
  const [text, setText] = useState(() => searchParams.get("q") ?? "");
  const words = (searchParams.get("q") ?? "").trim();
  useEffect(() => {
    const timer = setTimeout(() => {
      const next = text.trim();
      if (next !== words) router.replace(next ? `/explore?${new URLSearchParams({ q: next })}` : "/explore", { scroll: false });
    }, WAIT_MS);
    return () => clearTimeout(timer);
  }, [text, words, router]);
  const overviews = useQueries({
    queries: shown.map((space) => ({
      queryKey: queryKeys.knowledge.overview(space.id),
      queryFn: () => api<SpaceOverview>(`/spaces/${space.id}/overview`),
      enabled: words.length < 2,
    })),
  });

  return (
    <main className="relative min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,1fr)] gap-6 p-4 sm:p-6">
        <header className="grid gap-4">
          <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
            <div className="grid gap-1">
              <h1 className="text-xl font-semibold tracking-tight">Explore</h1>
              <p className="text-sm text-muted-foreground">Find what your documents say, and where they say it.</p>
            </div>
            <ExploreTabs current="search" hrefs={{ search: "/explore", map: `/graph/${first}?view=map`, facts: `/graph/${first}?view=facts` }} />
          </div>
          <div className="relative max-w-2xl">
            <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3.5 size-5 -translate-y-1/2 text-muted-foreground" />
            <Input type="search" autoFocus aria-label="Search your documents" placeholder="Search your documents" value={text} maxLength={100}
              onChange={(event) => setText(event.target.value)} className="h-12 rounded-xl pl-11 text-base md:text-base" />
          </div>
        </header>
        {spaces.error && <QueryError error={spaces.error} retry={() => void spaces.refetch()} />}
        {words.length >= 2 ? <Results words={words} names={names} />
          : spaces.isSuccess && !shown.length ? <p className="text-muted-foreground">No documents yet. They show here once an admin approves them.</p>
            : shown.map((space, index) => <SpaceShelf key={space.id} space={space} overview={overviews[index]?.data} />)}
      </div>
    </main>
  );
}
