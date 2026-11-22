"use client";

import { useQuery } from "@tanstack/react-query";
import { MessageSquare, Network, Route, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { EntityChip, PageChip, SourceChip } from "@/components/graph/chips";
import { askAbout, chatAbout } from "@/components/graph/entity-search";
import { RELATIONS, relation } from "@/components/graph/relations";
import { TypeDot } from "@/components/graph/type-dot";
import { Button, buttonVariants } from "@/components/ui/button";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { plainWords } from "@/lib/format";
import type { Entity, EntityRef, Fact, SpaceId } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

const ORDER = Object.keys(RELATIONS);
const GROUPINGS = [
  { value: "relation", label: "By relation" },
  { value: "document", label: "By document" },
] as const;
type Grouping = (typeof GROUPINGS)[number]["value"];

function FactItem({ fact, other, highlighted, onOpen }: {
  fact: Fact;
  other: EntityRef | null;
  highlighted: boolean;
  onOpen: (id: string) => void;
}) {
  const item = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (highlighted) item.current?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [highlighted]);
  return (
    <li ref={item}
      className={cn("grid grid-cols-[minmax(0,1fr)] gap-1.5 rounded-lg border bg-card p-2.5 text-sm",
        highlighted && "border-primary/50 ring-3 ring-primary/15")}>
      <p className="leading-relaxed">{fact.statement}</p>
      {(fact.value || fact.condition) && (
        <p className="text-xs text-muted-foreground">
          {fact.value && <span className="font-medium text-foreground">{fact.value}</span>}
          {fact.value && fact.condition && " · "}
          {fact.condition}
        </p>
      )}
      <blockquote className="border-l-2 pl-2 text-xs text-muted-foreground italic wrap-anywhere">“{plainWords(fact.quote)}”</blockquote>
      <div className="flex flex-wrap items-center gap-1.5">
        {other && <EntityChip entity={other} onOpen={onOpen} />}
        <SourceChip documentId={fact.document_id} filename={fact.filename} page={fact.page} />
      </div>
    </li>
  );
}

interface Group {
  key: string;
  label: string;
  rank: number;
  items: { fact: Fact; other: EntityRef | null }[];
}

/** Facts grouped by how they read from this entity ("Approves", "Approved by", …) or by document. */
function groupFacts(entity: Entity, facts: Fact[], grouping: Grouping): Group[] {
  const groups = new Map<string, Group>();
  for (const fact of facts) {
    const outgoing = fact.subject.id === entity.id;
    const words = relation(fact.predicate);
    const key = grouping === "document" ? fact.document_id : outgoing ? words.outgoing : words.incoming;
    const label = grouping === "document" ? fact.filename : key;
    const rank = grouping === "document" ? 0 : ORDER.indexOf(fact.predicate) + (outgoing ? 0 : ORDER.length);
    const group = groups.get(key) ?? { key, label, rank, items: [] };
    group.items.push({ fact, other: outgoing ? fact.object : fact.subject });
    groups.set(key, group);
  }
  return [...groups.values()].sort((a, b) => a.rank - b.rank || a.label.localeCompare(b.label));
}

function useEntity(spaceId: SpaceId, entityId: string, documentId: string | null) {
  return useQuery({
    queryKey: queryKeys.knowledge.entity(spaceId, entityId, documentId),
    queryFn: () => api<Entity>(`/spaces/${spaceId}/entities/${entityId}${documentId ? `?document_id=${documentId}` : ""}`),
  });
}

/** The facts that link the focus and an entity picked in the lanes. An entity two steps out shares
 * no fact with the focus, so the view offers the chain that connects them. */
function PairView({ entity, other, otherRef, onOpen, onExpand, onFind, onClear }: {
  entity: Entity;
  other: string;
  otherRef: EntityRef | null;
  onOpen: (id: string) => void;
  onExpand: (id: string) => void;
  onFind: (source: string, target: string) => void;
  onClear: () => void;
}) {
  const facts = entity.facts.filter((fact) => fact.subject.id === other || fact.object?.id === other);
  const ref = facts[0] ? (facts[0].subject.id === other ? facts[0].subject : facts[0].object) : otherRef;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
      <header className="grid grid-cols-[minmax(0,1fr)] gap-2">
        <div className="flex items-start gap-2">
          <h2 className="min-w-0 flex-1 text-base font-semibold wrap-anywhere">
            {entity.name} and {ref?.name ?? "this entity"}
          </h2>
          <Button variant="ghost" size="icon-sm" aria-label="Back to all facts" onClick={onClear}><X /></Button>
        </div>
        {ref && (
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="soft" onClick={() => onOpen(ref.id)}><Network /> Open {ref.name}</Button>
            <Button size="sm" variant="outline" onClick={() => onExpand(ref.id)}>Show its links here</Button>
          </div>
        )}
      </header>
      <ul className="grid grid-cols-[minmax(0,1fr)] gap-2">
        {facts.map((fact) => <FactItem key={fact.id} fact={fact} other={null} highlighted={false} onOpen={onOpen} />)}
      </ul>
      {facts.length === 0 && (
        <div className="grid justify-items-start gap-2">
          <p className="text-sm text-muted-foreground">No fact links these two directly.</p>
          {ref && <Button size="sm" variant="outline" onClick={() => onFind(entity.id, ref.id)}><Route /> Show how they connect</Button>}
        </div>
      )}
    </div>
  );
}

export function EntityPanel({ spaceId, entityId, documentId, selected, selectedRef, highlight, onOpen, onSelect, onExpand, onFind, onConnect }: {
  spaceId: SpaceId;
  entityId: string;
  /** The document the graph is showing, whose facts alone the panel lists; null for all. */
  documentId: string | null;
  /** An entity picked in the lanes, and its name from the graph. */
  selected: string | null;
  selectedRef: EntityRef | null;
  /** A fact picked in search, shown highlighted. */
  highlight: string | null;
  onOpen: (id: string) => void;
  onSelect: (id: string | null) => void;
  onExpand: (id: string) => void;
  onFind: (source: string, target: string) => void;
  onConnect: () => void;
}) {
  const me = useMe();
  const query = useEntity(spaceId, entityId, documentId);
  const [grouping, setGrouping] = useState<Grouping>("relation");
  if (query.error) return <p className="text-sm text-muted-foreground">{query.error.message}</p>;
  if (!query.data) return <Skeleton className="h-40 w-full" />;
  const entity = query.data;
  if (selected) {
    return <PairView entity={entity} other={selected} otherRef={selectedRef} onOpen={onOpen} onExpand={onExpand} onFind={onFind} onClear={() => onSelect(null)} />;
  }
  const language = me.data?.chat_language ?? "en";

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-5">
      <header className="grid grid-cols-[minmax(0,1fr)] gap-2">
        <h2 className="text-base font-semibold wrap-anywhere">{entity.name}</h2>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
          <span className="flex items-center gap-1.5 rounded-full bg-muted px-2 py-0.5 font-medium">
            <TypeDot type={entity.type} /> {entity.type}
          </span>
          {entity.aliases.length > 0 && <span className="text-muted-foreground">Also: {entity.aliases.join(", ")}</span>}
        </div>
        <div className="flex flex-wrap gap-2">
          <Link href={chatAbout(spaceId, askAbout(entity.name, language))}
            className={buttonVariants({ variant: "soft", size: "sm" })}>
            <MessageSquare /> Ask about this
          </Link>
          <Button size="sm" variant="outline" onClick={onConnect}><Route /> Connect to…</Button>
        </div>
      </header>

      {entity.facts.length > 0 && (
        <SegmentedControl label="Group facts" options={[...GROUPINGS]} value={grouping} onChange={setGrouping} />
      )}

      {groupFacts(entity, entity.facts, grouping).map((group) => (
        <section key={group.key} className="grid grid-cols-[minmax(0,1fr)] gap-2" aria-label={group.label}>
          <h3 className="text-xs font-medium text-muted-foreground wrap-anywhere">{group.label}</h3>
          <ul className="grid grid-cols-[minmax(0,1fr)] gap-2">
            {group.items.map(({ fact, other }) => (
              <FactItem key={fact.id} fact={fact} other={other} highlighted={fact.id === highlight} onOpen={onOpen} />
            ))}
          </ul>
        </section>
      ))}

      <section className="grid grid-cols-[minmax(0,1fr)] gap-2" aria-label="Mentioned in">
        <h3 className="text-xs font-medium text-muted-foreground">Mentioned in</h3>
        <ul className="grid grid-cols-[minmax(0,1fr)] gap-2 text-sm">
          {entity.documents.map((doc) => (
            <li key={doc.document_id} className="grid grid-cols-[minmax(0,1fr)] gap-1.5 rounded-lg border p-2.5">
              <Link href={`/document/${doc.document_id}`} className="font-medium wrap-anywhere hover:underline">{doc.filename}</Link>
              {doc.descriptions.map((description) => (
                <p key={description} className="text-xs leading-relaxed text-muted-foreground">{description}</p>
              ))}
              <div className="flex flex-wrap gap-1">
                {doc.pages.map((page) => (
                  <PageChip key={page} documentId={doc.document_id} filename={doc.filename} page={page} />
                ))}
              </div>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
