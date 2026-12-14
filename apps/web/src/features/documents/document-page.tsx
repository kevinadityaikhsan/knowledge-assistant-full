"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronRight, CornerDownRight, Eye, FileX, MessageSquare, Network } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { useDocumentViewer } from "@/components/document-viewer";
import { DocumentActivity, KnowledgeField, UsageField } from "@/features/documents/document-fields";
import { ActiveSwitch } from "@/features/documents/document-row";
import { IndexingStages, StatusTimeline } from "@/features/documents/indexing-record";
import { OriginalFile } from "@/features/documents/original-file";
import { useDocument } from "@/lib/documents";
import { DocumentFacts, FileIcon } from "@/features/documents/status-badge";
import { Tag } from "@/components/tag";
import { EntityChip, PageChip } from "@/features/graph/chips";
import { exploreHref, topicHref } from "@/features/graph/routes";
import { QueryError } from "@/components/query-error";
import { RELATIONS, relation } from "@/features/graph/relations";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { inLanguage, useReaderLanguage } from "@/lib/language";
import { STATUS_LABELS, formatDate, isSpreadsheet } from "@/lib/format";
import type { DocumentChange, DocumentChanges, Fact, GraphResponse, KnowledgeDocument } from "@/lib/types";
import { cn } from "@/lib/utils";
import { graphQuery, queryKeys } from "@/lib/query-keys";

const ORDER = Object.keys(RELATIONS);
// Relations folded by default, so the ones that state rules open first.
const FOLDED = ["has_value", "part_of", "uses", "related_to"];
const ENTITIES_SHOWN = 24;
// Characters of a change's wording shown without folding it.
const WORDING_SHOWN = 300;
const KINDS: Record<DocumentChange["kind"], { label: string; className: string }> = {
  added: { label: "Added", className: "bg-emerald-50 text-emerald-800 dark:bg-emerald-400/10 dark:text-emerald-300" },
  removed: { label: "Removed", className: "bg-red-50 text-red-800 dark:bg-red-400/10 dark:text-red-300" },
  changed: { label: "Changed", className: "bg-amber-50 text-amber-900 dark:bg-amber-400/10 dark:text-amber-200" },
};

function Section({ title, children, className }: { title: string; children: React.ReactNode; className?: string }) {
  return (
    <section aria-label={title} className={cn("grid grid-cols-[minmax(0,1fr)] content-start gap-3 rounded-xl border bg-card p-4", className)}>
      <h2 className="text-sm font-semibold">{title}</h2>
      {children}
    </section>
  );
}

/** A version's own words for a change, long ones folded to their first lines. */
function Wording({ label, text }: { label: string; text: string }) {
  const words = <><span className="font-medium">{label}:</span> “{text}”</>;
  if (text.length <= WORDING_SHOWN) return <p className="text-xs text-muted-foreground">{words}</p>;
  return (
    <details className="group text-xs text-muted-foreground">
      <summary className="cursor-pointer list-none">
        <span className="line-clamp-2 group-open:line-clamp-none">{words}</span>
        <span className="font-medium text-primary group-open:hidden">Show all</span>
        <span className="hidden font-medium text-primary group-open:inline">Show less</span>
      </summary>
    </details>
  );
}

/** What changed since the version this document replaced, each change with its words before and after. */
function Changes({ document, changes }: { document: KnowledgeDocument; changes: DocumentChanges }) {
  return (
    <Section title="What changed in this version">
      <p className="text-xs text-muted-foreground">
        Compared with <span className="wrap-anywhere">{changes.previous.filename}</span>, indexed {formatDate(changes.previous.indexed_at)}.
      </p>
      {!changes.tables_compared && <p className="text-sm text-destructive">The table values could not be compared.</p>}
      {changes.items.length === 0 ? (
        changes.tables_compared && <p className="text-sm text-muted-foreground">This version says the same as the previous one.</p>
      ) : (
        <ul className="grid grid-cols-[minmax(0,1fr)] gap-3">
          {changes.items.map((change, index) => (
            <li key={index} className="grid grid-cols-[minmax(0,1fr)] gap-1.5 border-l-2 pl-3">
              <p className="flex flex-wrap items-center gap-2 text-sm">
                <span className={cn("rounded-full px-2 py-0.5 text-xs font-medium", KINDS[change.kind].className)}>
                  {KINDS[change.kind].label}
                </span>
                <span className="min-w-0 flex-1 font-medium">{change.summary}</span>
                {change.kind === "removed" ? (
                  <span className="text-xs text-muted-foreground">was on p. {change.page}</span>
                ) : (
                  <PageChip documentId={document.id} filename={document.filename} page={change.page} />
                )}
              </p>
              {change.before && <Wording label="Before" text={change.before} />}
              {change.after && <Wording label="Now" text={change.after} />}
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

/** The document's facts grouped by relation, with rules open and the long tail folded. */
function Facts({ document, facts }: { document: KnowledgeDocument; facts: Fact[] }) {
  const groups = new Map<string, Fact[]>();
  for (const fact of facts) groups.set(fact.predicate, [...(groups.get(fact.predicate) ?? []), fact]);
  const ordered = [...groups.entries()].sort(([a], [b]) => ORDER.indexOf(a) - ORDER.indexOf(b));
  return (
    <Section title="What it says">
      {ordered.length === 0 && <p className="text-sm text-muted-foreground">No facts in the graph for this document.</p>}
      {ordered.map(([predicate, items]) => (
        <details key={predicate} open={!FOLDED.includes(predicate)} className="group grid gap-2">
          <summary className="flex cursor-pointer items-center gap-1.5 text-xs font-medium text-muted-foreground select-none">
            <ChevronRight aria-hidden className="size-3.5 transition-transform group-open:rotate-90" />
            {relation(predicate).outgoing} <span className="tabular-nums">{items.length}</span>
          </summary>
          <ul className="mt-2 grid grid-cols-[minmax(0,1fr)] gap-2">
            {items.map((fact) => (
              <li key={fact.id} className="grid grid-cols-[minmax(0,1fr)] gap-1 rounded-lg border p-2.5 text-sm">
                <p className="leading-relaxed">{fact.statement}</p>
                {(fact.value || fact.condition) && (
        <div className="grid gap-0.5 text-xs">
          {fact.value && <p className="font-medium">{fact.value}</p>}
          {fact.condition && <p className="text-muted-foreground">{fact.condition}</p>}
        </div>
                )}
                <span><PageChip documentId={document.id} filename={document.filename} page={fact.page} quote={fact.quote} /></span>
              </li>
            ))}
          </ul>
        </details>
      ))}
    </Section>
  );
}

export function DocumentPage() {
  const { id } = useParams<{ id: string }>();
  const me = useMe();
  const view = useDocumentViewer();
  const admin = me.data?.user.role === "admin";
  const language = useReaderLanguage();
  const query = useDocument(id);
  const document = query.data;
  const active = document?.status === "indexed";
  const facts = useQuery({
    queryKey: queryKeys.knowledge.facts(document?.space_id ?? "", "document", id),
    queryFn: () => api<Fact[]>(`/spaces/${document!.space_id}/facts?document_id=${id}&limit=500`),
    enabled: active,
  });
  const request = graphQuery({ documentId: id, limit: 80 });
  const graph = useQuery({
    queryKey: queryKeys.knowledge.graph(document?.space_id ?? "", request),
    queryFn: () => api<GraphResponse>(`/spaces/${document!.space_id}/graph?${request}`),
    enabled: active,
  });

  if (query.error) {
    const missing = query.error instanceof ApiError && query.error.status === 404;
    return (
      <main className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
        <FileX aria-hidden className="size-8 text-muted-foreground/60" />
        <div className="grid gap-1">
          <h1 className="font-semibold">{missing ? "This document isn't available" : "The document couldn't be loaded"}</h1>
          <p className="max-w-sm text-sm text-balance text-muted-foreground">
            {missing ? "It may have been removed, or it's someone else's upload." : query.error.message}
          </p>
        </div>
        <Link href="/documents" className={buttonVariants({ variant: "outline", size: "sm" })}>Back to documents</Link>
      </main>
    );
  }
  if (!document) return <main className="flex-1 p-6"><Skeleton className="h-40 w-full" /></main>;

  const entities = active ? [...(graph.data?.nodes ?? [])].sort((a, b) => b.degree - a.degree) : [];
  const related = active ? graph.data?.related_documents ?? [] : [];
  const questions = (document.questions ?? []).map((question) => inLanguage(question, language));

  return (
    <main className="relative min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,1fr)] gap-4 p-4 sm:p-6">
        <nav aria-label="Document navigation" className="text-sm text-muted-foreground">
          <Link href="/documents" className="inline-flex items-center gap-1.5 hover:text-foreground">
            <ArrowLeft aria-hidden className="size-3.5" /> Documents
          </Link>
        </nav>

        <header className="overflow-hidden rounded-xl border bg-card">
          <div className="grid gap-3 p-4 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
            <div className="flex min-w-0 items-center gap-3">
              <FileIcon format={document.source_format} className="size-10" />
              <h1 className="min-w-0 text-xl font-semibold tracking-tight wrap-anywhere">{document.filename}</h1>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {active && <Link href={`/chat?document=${document.id}`} className={buttonVariants()}>
                <MessageSquare /> Ask about this document
              </Link>}
              {["indexed", "inactive", "pending_review", "queued", "processing", "failed"].includes(document.status) && (
                <>
                  {!isSpreadsheet(document) && <Button variant="outline" onClick={() => view({ documentId: document.id, filename: document.filename })}><Eye /> View PDF</Button>}
                  {document.original_available && <OriginalFile documentId={document.id} filename={document.filename} />}
                </>
              )}
              {active && (
                <Link href={exploreHref("map", { space: document.space_id, document: document.id })} className={buttonVariants({ variant: "outline" })}>
                  <Network /> Explore in graph
                </Link>
              )}
            </div>
          </div>
          <DocumentFacts document={document} stateControl={admin && ["indexed", "inactive"].includes(document.status)
            ? <ActiveSwitch document={document} /> : undefined} />
        </header>

        {document.summary && (
          <Section title="Summary">
            <p className="text-[15px] leading-relaxed text-foreground/85">{document.summary}</p>
          </Section>
        )}
        {document.status === "inactive" && (
          <p className="rounded-lg bg-muted px-3 py-2 text-sm text-muted-foreground">
            This document is switched off: answers and the graph leave it out until an admin switches it on.
          </p>
        )}
        {document.replaced_by && (
          <p className="rounded-lg bg-muted px-3 py-2 text-sm">
            A newer version replaced this one. <Link href={`/document/${document.replaced_by}`} className="font-medium text-primary hover:underline">Open the current version</Link>
          </p>
        )}

        <div className="grid grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
          <div className="grid grid-cols-[minmax(0,1fr)] content-start gap-5">
            {document.changes && <Changes document={document} changes={document.changes} />}
            {active && questions.length > 0 && (
              <Section title="Questions it answers">
                <ul className="grid gap-1.5">
                  {questions.map((question) => (
                    <li key={question}>
                      <Link href={`/chat?${new URLSearchParams({ document: document.id, q: question })}`}
                        className="flex items-start gap-2 rounded-lg border px-3 py-2 text-sm transition-colors hover:border-primary/40 hover:bg-accent">
                        <CornerDownRight aria-hidden className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
                        {question}
                      </Link>
                    </li>
                  ))}
                </ul>
              </Section>
            )}
            {active && facts.error && <QueryError error={facts.error} retry={() => void facts.refetch()} />}
            {active && (facts.data ? <Facts document={document} facts={facts.data} /> : facts.error ? null : <Skeleton className="h-40 w-full" />)}
          </div>

          <aside className="grid grid-cols-[minmax(0,1fr)] content-start gap-5">
            {active && graph.error && <QueryError error={graph.error} retry={() => void graph.refetch()} />}
            {entities.length > 0 && (
              <Section title="People, forms and topics">
                <div className="flex flex-wrap gap-1.5">
                  {entities.slice(0, ENTITIES_SHOWN).map((entity) => (
                    <EntityChip key={entity.id} entity={entity} href={topicHref(document.space_id, entity.id)} />
                  ))}
                </div>
              </Section>
            )}
            {related.length > 0 && (
              <Section title="Shares entities with">
                <ul className="grid grid-cols-[minmax(0,1fr)] gap-1.5 text-sm">
                  {related.map((other) => (
                    <li key={other.id} className="flex items-center gap-2">
                      <Link href={`/document/${other.id}`} className="min-w-0 flex-1 truncate hover:underline">{other.filename}</Link>
                      <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{other.shared_entities} shared</span>
                    </li>
                  ))}
                </ul>
              </Section>
            )}
            {(document.previous_versions?.length ?? 0) > 0 && (
              <Section title="Earlier versions">
                <ul className="grid gap-1.5 text-sm">
                  {document.previous_versions!.map((version) => (
                    <li key={version.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-muted-foreground">
                      <Tag>{STATUS_LABELS[version.status]}</Tag>
                      <span>Uploaded by {version.uploaded_by.name}</span>
                      <span className="text-xs">Ready {formatDate(version.indexed_at)}</span>
                    </li>
                  ))}
                </ul>
              </Section>
            )}
            <Section title="Details">
              <section aria-label="Document activity" className="grid gap-2">
                <h3 className="text-sm font-semibold">Document activity</h3>
                <DocumentActivity document={document} />
              </section>
              {document.usage && document.usage.cost_usd > 0 && <UsageField usage={document.usage} />}
              {admin && document.knowledge && <KnowledgeField knowledge={document.knowledge} />}
              <IndexingStages document={document} />
            </Section>
            <details className="group rounded-xl border bg-card p-4">
              <summary className="flex cursor-pointer items-center gap-1.5 text-sm font-semibold">
                <ChevronRight aria-hidden className="size-3.5 transition-transform group-open:rotate-90" /> History
              </summary>
              <div className="pt-3"><StatusTimeline document={document} /></div>
            </details>
          </aside>
        </div>
      </div>
    </main>
  );
}
