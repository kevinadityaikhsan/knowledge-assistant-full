"use client";

import { ExternalLink, FileText, Lightbulb, MessageSquare } from "lucide-react";
import Link from "next/link";

import { EntityChip, SourceChip } from "@/components/graph/chips";
import { askAbout, chatAbout } from "@/components/graph/entity-search";
import { TypeDot } from "@/components/graph/type-dot";
import { Skeleton } from "@/components/ui/skeleton";
import type { GraphNode, SpaceId, SpaceOverview } from "@/lib/types";
import { cn } from "@/lib/utils";

const MOST_CONNECTED = 12;

function Heading({ children }: { children: React.ReactNode }) {
  return <h2 className="text-xs font-medium text-muted-foreground">{children}</h2>;
}

/** Where to begin in a space: its documents, what links them, a fact worth knowing, and the most
 * connected entities, which also serve keyboard and screen-reader use. */
export function StartHere({ spaceId, overview, nodes, documentId, onDocument, onOpen }: {
  spaceId: SpaceId;
  overview: SpaceOverview | undefined;
  nodes: GraphNode[];
  documentId: string | null;
  onDocument: (documentId: string | null) => void;
  onOpen: (entityId: string) => void;
}) {
  if (!overview) return <Skeleton className="h-48 w-full" />;
  const fact = !documentId || overview.fact?.document_id === documentId ? overview.fact : null;
  const shown = documentId ? overview.documents.filter((doc) => doc.id === documentId) : overview.documents;
  // The space's entity total counts shared entities once, so only a filtered view adds up its documents.
  const count = (key: "facts" | "entities") => (documentId ? shown.reduce((total, doc) => total + doc[key], 0) : overview[key]);
  const totals = [
    { label: shown.length === 1 ? "Document" : "Documents", value: shown.length },
    { label: "Facts", value: count("facts") },
    { label: "Entities", value: count("entities") },
  ];
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-5">
      <div className="grid grid-cols-[minmax(0,1fr)] gap-2">
        <dl className="grid grid-cols-3 divide-x rounded-lg border bg-card">
          {totals.map(({ label, value }) => (
            <div key={label} className="flex flex-col-reverse gap-0.5 px-3 py-2">
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="text-lg leading-tight font-semibold tabular-nums">{value.toLocaleString("en-US")}</dd>
            </div>
          ))}
        </dl>
        <p className="text-xs text-muted-foreground">Pick an entity on the map or below to see what the documents say about it.</p>
      </div>

      <section className="grid grid-cols-[minmax(0,1fr)] gap-1.5" aria-label="Documents">
        <Heading>{documentId ? "Showing one document" : "Documents"}</Heading>
        <ul className="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          {shown.map((doc) => (
            <li key={doc.id} className="flex items-center gap-1 rounded-md transition-colors hover:bg-card">
              <button type="button" onClick={() => onDocument(documentId === doc.id ? null : doc.id)}
                aria-pressed={documentId === doc.id}
                className="flex min-w-0 flex-1 items-center gap-2 px-2 py-1.5 text-left text-sm pointer-coarse:py-2.5">
                <FileText aria-hidden className="size-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate">{doc.filename}</span>
                <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{doc.facts} facts</span>
              </button>
              <Link href={`/document/${doc.id}`} aria-label={`Open ${doc.filename}`}
                className="mr-1 rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground">
                <ExternalLink aria-hidden className="size-3.5" />
              </Link>
            </li>
          ))}
        </ul>
        {documentId && (
          <button type="button" onClick={() => onDocument(null)} className="w-fit px-2 text-xs font-medium text-primary hover:underline">
            Show every document
          </button>
        )}
      </section>

      {overview.shared.length > 0 && !documentId && (
        <section className="grid grid-cols-[minmax(0,1fr)] gap-1.5" aria-label="Shared by documents">
          <Heading>In more than one document</Heading>
          <div className="flex flex-wrap gap-1.5">
            {overview.shared.map((entity) => <EntityChip key={entity.id} entity={entity} onOpen={onOpen} />)}
          </div>
        </section>
      )}

      {fact && (
        <section className="grid grid-cols-[minmax(0,1fr)] gap-2 rounded-lg border bg-card p-3" aria-label="Did you know?">
          <h2 className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <Lightbulb aria-hidden className="size-3.5" /> Did you know?
          </h2>
          <p className="text-sm leading-relaxed">{fact.statement}</p>
          <div className="flex flex-wrap items-center gap-1.5">
            <SourceChip documentId={fact.document_id} filename={fact.filename} page={fact.page} />
            <Link href={chatAbout(spaceId, askAbout(fact.subject.name, overview.language))}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground pointer-coarse:py-1.5">
              <MessageSquare aria-hidden className="size-3" /> Ask about this
            </Link>
          </div>
        </section>
      )}

      <section className="grid grid-cols-[minmax(0,1fr)] gap-1.5" aria-label="Most connected">
        <Heading>Most connected</Heading>
        <ul className="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          {[...nodes].sort((a, b) => b.degree - a.degree).slice(0, MOST_CONNECTED).map((node) => (
            <li key={node.id}>
              <button type="button" onClick={() => onOpen(node.id)}
                className={cn("flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm transition-colors hover:bg-card pointer-coarse:py-2.5")}>
                <TypeDot type={node.type} />
                <span className="min-w-0 flex-1 truncate">{node.name}</span>
                <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{node.degree} facts</span>
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
