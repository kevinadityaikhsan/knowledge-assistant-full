"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronRight, CornerDownRight, Eye, FileX, MessageSquare, Network } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { useDocumentViewer } from "@/components/document-viewer";
import { Field, KnowledgeField } from "@/components/documents/document-dialog";
import { ActiveSwitch } from "@/components/documents/document-row";
import { IndexingStages, StatusTimeline } from "@/components/documents/indexing-record";
import { FileIcon, StatusBadge } from "@/components/documents/status-badge";
import { EntityChip, PageChip } from "@/components/graph/chips";
import { RELATIONS, relation } from "@/components/graph/relations";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { SPACE_NAMES, STATUS_LABELS, formatBytes, formatDate, formatPageCount } from "@/lib/format";
import type { DocumentChange, DocumentChanges, Fact, GraphData, KnowledgeDocument, SpaceOverview } from "@/lib/types";
import { cn } from "@/lib/utils";

const ORDER = Object.keys(RELATIONS);
// Relations that state rules open by default; values from tables and loose links stay folded.
const FOLDED = ["has_value", "part_of", "uses", "related_to"];
const ENTITIES_SHOWN = 24;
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

/** What changed since the version this document replaced, each change with its words before and after. */
function Changes({ document, changes }: { document: KnowledgeDocument; changes: DocumentChanges }) {
  return (
    <Section title="What changed in this version">
      <p className="text-xs text-muted-foreground">
        Compared with the version indexed {formatDate(changes.previous.indexed_at)}.
      </p>
      {changes.items.length === 0 ? (
        <p className="text-sm text-muted-foreground">This version says the same as the previous one.</p>
      ) : (
        <ul className="grid grid-cols-[minmax(0,1fr)] gap-3">
          {changes.items.map((change, index) => (
            <li key={index} className="grid grid-cols-[minmax(0,1fr)] gap-1.5 border-l-2 pl-3">
              <p className="flex flex-wrap items-center gap-2 text-sm">
                <span className={cn("rounded-full px-2 py-0.5 text-xs font-medium", KINDS[change.kind].className)}>
                  {KINDS[change.kind].label}
                </span>
                <span className="min-w-0 flex-1 font-medium">{change.summary}</span>
                <PageChip documentId={document.id} filename={document.filename} page={change.page} />
              </p>
              {change.before && <p className="text-xs text-muted-foreground"><span className="font-medium">Before:</span> “{change.before}”</p>}
              {change.after && <p className="text-xs text-muted-foreground"><span className="font-medium">Now:</span> “{change.after}”</p>}
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

/** The document's facts, grouped by relation; the rules open, the long tail folded. */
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
                  <p className="text-xs text-muted-foreground">
                    {fact.value && <span className="font-medium text-foreground">{fact.value}</span>}
                    {fact.value && fact.condition && " · "}
                    {fact.condition}
                  </p>
                )}
                <span><PageChip documentId={document.id} filename={document.filename} page={fact.page} /></span>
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
  const language = me.data?.chat_language ?? "en";
  const query = useQuery({ queryKey: ["document", id], queryFn: () => api<KnowledgeDocument>(`/documents/${id}`) });
  const document = query.data;
  const active = document?.status === "indexed";
  const facts = useQuery({
    queryKey: ["facts", document?.space_id, "document", id],
    queryFn: () => api<Fact[]>(`/spaces/${document!.space_id}/facts?document_id=${id}&limit=500`),
    enabled: active,
  });
  const graph = useQuery({
    queryKey: ["graph", document?.space_id, null, "1", id],
    queryFn: () => api<GraphData>(`/spaces/${document!.space_id}/graph?document_id=${id}&limit=80`),
    enabled: active,
  });
  // The space's overview names the documents this one shares entities with.
  const overview = useQuery({
    queryKey: ["space-overview", document?.space_id],
    queryFn: () => api<SpaceOverview>(`/spaces/${document!.space_id}/overview`),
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

  const entities = [...(graph.data?.nodes ?? [])].sort((a, b) => b.degree - a.degree);
  const shared = new Map<string, number>();
  entities.forEach((node) => node.document_ids.forEach((other) => other !== id && shared.set(other, (shared.get(other) ?? 0) + 1)));
  const names = new Map((overview.data?.documents ?? []).map((doc) => [doc.id, doc.filename]));
  const questions = (document.questions ?? []).map((question) => (language === "id" ? question.id : question.en));

  return (
    <main className="relative min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,1fr)] gap-5 p-4 sm:p-6">
        <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-sm text-muted-foreground">
          <Link href="/documents" className="hover:text-foreground">Documents</Link>
          <ChevronRight aria-hidden className="size-3.5" />
          <span aria-current="page" className="min-w-0 truncate text-foreground">{document.filename}</span>
        </nav>

        <header className="flex flex-wrap items-start gap-4">
          <FileIcon format={document.source_format} className="size-12" />
          <div className="grid min-w-0 flex-1 gap-1.5">
            <h1 className="text-xl font-semibold tracking-tight wrap-anywhere">{document.filename}</h1>
            <p className="text-sm text-muted-foreground">
              {SPACE_NAMES[document.space_id]} · {document.source_format.toUpperCase()} · {formatBytes(document.size_bytes)} ·{" "}
              {formatPageCount(document.page_count)}
            </p>
            <div className="flex flex-wrap items-center gap-2"><StatusBadge status={document.status} /></div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {["indexed", "inactive", "pending_review", "queued", "processing", "failed"].includes(document.status) && (
              <Button variant="soft" onClick={() => view({ documentId: document.id, filename: document.filename })}><Eye /> View PDF</Button>
            )}
            {active && (
              <>
                <Link href={`/chat?document=${document.id}`} className={buttonVariants({ variant: "outline" })}>
                  <MessageSquare /> Ask about it
                </Link>
                <Link href={`/graph/${document.space_id}?document=${document.id}&view=map`} className={buttonVariants({ variant: "outline" })}>
                  <Network /> Explore in graph
                </Link>
              </>
            )}
            {admin && (document.status === "indexed" || document.status === "inactive") && (
              <span className="rounded-lg border px-3 py-1.5"><ActiveSwitch document={document} withLabel /></span>
            )}
          </div>
        </header>

        {document.summary && <p className="max-w-3xl leading-relaxed text-muted-foreground">{document.summary}</p>}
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
            {active && (facts.data ? <Facts document={document} facts={facts.data} /> : <Skeleton className="h-40 w-full" />)}
          </div>

          <aside className="grid grid-cols-[minmax(0,1fr)] content-start gap-5">
            {entities.length > 0 && (
              <Section title="Key entities">
                <div className="flex flex-wrap gap-1.5">
                  {entities.slice(0, ENTITIES_SHOWN).map((entity) => (
                    <EntityChip key={entity.id} entity={entity} href={`/graph/${document.space_id}?entity=${entity.id}&view=map`} />
                  ))}
                </div>
              </Section>
            )}
            {shared.size > 0 && (
              <Section title="Shares entities with">
                <ul className="grid grid-cols-[minmax(0,1fr)] gap-1.5 text-sm">
                  {[...shared.entries()].filter(([other]) => names.has(other)).sort((a, b) => b[1] - a[1]).map(([other, count]) => (
                    <li key={other} className="flex items-center gap-2">
                      <Link href={`/document/${other}`} className="min-w-0 flex-1 truncate hover:underline">{names.get(other) ?? other}</Link>
                      <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{count} shared</span>
                    </li>
                  ))}
                </ul>
              </Section>
            )}
            {(document.previous_versions?.length ?? 0) > 0 && (
              <Section title="Earlier versions">
                <ul className="grid gap-1.5 text-sm">
                  {document.previous_versions!.map((version) => (
                    <li key={version.id} className="text-muted-foreground">
                      {STATUS_LABELS[version.status]} · indexed {formatDate(version.indexed_at)} by {version.uploaded_by.name}
                    </li>
                  ))}
                </ul>
              </Section>
            )}
            <Section title="Details">
              <dl className="grid grid-cols-2 gap-x-4 gap-y-3">
                <Field label="Uploaded">{document.uploaded_by.name}<br />{formatDate(document.uploaded_at)}</Field>
                {document.reviewed_by && <Field label="Reviewed">{document.reviewed_by.name}<br />{formatDate(document.reviewed_at)}</Field>}
                {document.processing.finished_at && <Field label="Indexed">{formatDate(document.processing.finished_at)}</Field>}
                {admin && document.knowledge && <KnowledgeField knowledge={document.knowledge} />}
              </dl>
              <IndexingStages document={document} />
            </Section>
            <Section title="History"><StatusTimeline document={document} /></Section>
          </aside>
        </div>
      </div>
    </main>
  );
}
