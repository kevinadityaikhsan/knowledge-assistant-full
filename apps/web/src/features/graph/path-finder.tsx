"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowDown, Route, X } from "lucide-react";
import { useState } from "react";

import { EntityChip, SourceChip } from "@/features/graph/chips";
import { EntitySearch } from "@/features/graph/entity-search";
import { relation } from "@/features/graph/relations";
import { TypeDot } from "@/features/graph/type-dot";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverDescription, PopoverHeader, PopoverTitle, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import type { EntityRef, Fact, PathResult, SpaceId } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

/** The chains of facts between two entities, through one document's facts when `documentId` is set. */
export function usePaths(spaceId: SpaceId, from: string | null, to: string | null, documentId: string | null) {
  return useQuery({
    queryKey: queryKeys.knowledge.paths(spaceId, from, to, documentId),
    queryFn: () => {
      const params = new URLSearchParams({ source: from!, target: to!, ...(documentId ? { document_id: documentId } : {}) });
      return api<PathResult>(`/spaces/${spaceId}/paths?${params}`);
    },
    enabled: Boolean(from && to),
  });
}

function Picker({ spaceId, label, value, onChange }: {
  spaceId: SpaceId;
  label: string;
  value: EntityRef | null;
  onChange: (entity: EntityRef | null) => void;
}) {
  return (
    <div className="grid gap-1">
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      {value ? (
        <span className="flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-sm">
          <TypeDot type={value.type} />
          <span className="min-w-0 flex-1 truncate">{value.name}</span>
          <Button variant="ghost" size="icon-xs" aria-label={`Clear ${label.toLowerCase()}`} onClick={() => onChange(null)}><X /></Button>
        </span>
      ) : (
        <EntitySearch spaceId={spaceId} label={label} onSelect={onChange} className="sm:w-full" />
      )}
    </div>
  );
}

/** Mounted each time the popover opens, so it starts from the entity in view. */
function ConnectForm({ spaceId, from, onFind }: {
  spaceId: SpaceId;
  from: EntityRef | null;
  onFind: (source: string, target: string) => void;
}) {
  const [source, setSource] = useState<EntityRef | null>(from);
  const [target, setTarget] = useState<EntityRef | null>(null);
  return (
    <>
      <PopoverHeader>
        <PopoverTitle>How are two things connected?</PopoverTitle>
        <PopoverDescription>Pick two entities to see the chains of facts that link them.</PopoverDescription>
      </PopoverHeader>
      <Picker spaceId={spaceId} label="From" value={source} onChange={setSource} />
      <Picker spaceId={spaceId} label="To" value={target} onChange={setTarget} />
      <Button disabled={!source || !target || source.id === target.id}
        onClick={() => source && target && onFind(source.id, target.id)}>
        Show the connection
      </Button>
    </>
  );
}

/** Picks two entities and asks for the chains of facts between them. */
export function ConnectButton({ spaceId, from, open, onOpenChange, onFind, className }: {
  spaceId: SpaceId;
  from: EntityRef | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onFind: (source: string, target: string) => void;
  className?: string;
}) {
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger render={<Button variant="outline" aria-label="Connect two entities" className={className} />}>
        <Route /> <span className="max-sm:hidden">Connect</span>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 gap-3">
        <ConnectForm spaceId={spaceId} from={from} onFind={onFind} />
      </PopoverContent>
    </Popover>
  );
}

/** How a fact reads walking from `from` to the next entity along the path. */
function Step({ fact, from, next, onOpen }: { fact: Fact; from: EntityRef; next: EntityRef; onOpen: (id: string) => void }) {
  const forward = fact.subject.id === from.id;
  const words = relation(fact.predicate);
  return (
    <li className="ml-3 grid grid-cols-[minmax(0,1fr)] gap-1.5 border-l-2 border-dashed py-1 pl-4">
      <span className="flex items-center gap-1 text-xs font-medium text-muted-foreground">
        <ArrowDown aria-hidden className="size-3" /> {forward ? words.outgoing : words.incoming}
      </span>
      <p className="text-sm leading-relaxed">{fact.statement}</p>
      <span className="flex flex-wrap gap-1">
        <SourceChip documentId={fact.document_id} filename={fact.filename} page={fact.page} quote={fact.quote} />
      </span>
      <span className="sr-only">Next: </span>
      <span className="-ml-6 pt-1"><EntityChip entity={next} onOpen={onOpen} /></span>
    </li>
  );
}

/** The chains of facts between two entities, each a walk from one to the other. */
export function PathPanel({ spaceId, from, to, documentId, onOpen, onClear }: {
  spaceId: SpaceId;
  from: string;
  to: string;
  documentId: string | null;
  onOpen: (id: string) => void;
  onClear: () => void;
}) {
  const query = usePaths(spaceId, from, to, documentId);
  if (query.error) return <p className="text-sm text-muted-foreground">{query.error.message}</p>;
  if (!query.data) return <Skeleton className="h-40 w-full" />;
  const { source, target, paths } = query.data;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
      <header className="flex items-start gap-2">
        <h2 className="min-w-0 flex-1 text-base font-semibold wrap-anywhere">
          How {source.name} connects to {target.name}
        </h2>
        <Button variant="ghost" size="icon-sm" aria-label="Close the connection" onClick={onClear}><X /></Button>
      </header>
      {paths.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {documentId
            ? "No chain of up to six facts links these two in this document. Choose All documents to search every one."
            : "No chain of up to six facts links these two in the active documents."}
        </p>
      ) : (
        paths.map((path, index) => (
          <section key={index} aria-label={`Connection ${index + 1}`} className="grid grid-cols-[minmax(0,1fr)] gap-1 rounded-lg border bg-card p-3">
            <h3 className="flex justify-between gap-3 text-xs font-medium text-muted-foreground">
              <span>{paths.length > 1 ? `Connection ${index + 1} of ${paths.length}` : "Connection"}</span>
              <span className="tabular-nums">{path.facts.length === 1 ? "1 fact" : `${path.facts.length} facts`}</span>
            </h3>
            <span><EntityChip entity={path.entities[0]} onOpen={onOpen} /></span>
            <ol className="grid grid-cols-[minmax(0,1fr)] gap-1">
              {path.facts.map((fact, step) => (
                <Step key={fact.id} fact={fact} from={path.entities[step]} next={path.entities[step + 1]} onOpen={onOpen} />
              ))}
            </ol>
          </section>
        ))
      )}
    </div>
  );
}
