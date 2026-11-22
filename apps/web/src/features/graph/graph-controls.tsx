"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ListFilter } from "lucide-react";

import { documentsPath } from "@/lib/documents";
import { FAMILIES, familyOf } from "@/features/graph/colors";
import { TypeDot } from "@/features/graph/type-dot";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";
import { api } from "@/lib/api";
import type { GraphNode, KnowledgeDocument, Page, SpaceId } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

/** What pressing a legend family does, for its tooltip. */
export function legendHint(name: string, picked: boolean, only: Set<string>): string {
  if (!only.size) return `Show only ${name}`;
  if (!picked) return `Also show ${name}`;
  return only.size === 1 ? "Show every family again" : `Stop showing ${name}`;
}

/** The legend's families double as a filter: the picked families show alone, and with none picked
 * every family shows. */
export function Legend({ nodes, only, hubs, onPick }: {
  nodes: GraphNode[];
  only: Set<string>;
  hubs: boolean;
  onPick: (family: string) => void;
}) {
  const counts = new Map<string, number>();
  nodes.forEach((node) => counts.set(familyOf(node.type).id, (counts.get(familyOf(node.type).id) ?? 0) + 1));
  return (
    // Narrow screens give the legend a scrolling row above the graph.
    <div role="group" aria-label="Show only these entity families"
      className="z-10 flex shrink-0 gap-0.5 overflow-x-auto border-b p-1 text-xs lg:absolute lg:top-3 lg:left-3 lg:max-w-[calc(100%-1.5rem)] lg:flex-wrap lg:rounded-lg lg:border lg:bg-card/90 lg:shadow-xs lg:backdrop-blur">
      {hubs && (
        <span className="flex shrink-0 items-center gap-1.5 px-2 py-1 whitespace-nowrap text-muted-foreground pointer-coarse:py-1.5">
          <span aria-hidden className="size-2.5 rounded-full bg-foreground/80" /> Documents
        </span>
      )}
      {FAMILIES.filter(({ id }) => counts.has(id)).map(({ id, label, types }) => {
        const picked = only.has(id);
        return (
          <button key={id} type="button" aria-pressed={picked} onClick={() => onPick(id)}
            title={`${legendHint(label.toLowerCase(), picked, only)} (${types.join(", ")})`}
            className={cn("flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1 whitespace-nowrap transition-colors hover:bg-muted pointer-coarse:py-1.5",
              picked && "bg-accent text-accent-foreground ring-1 ring-primary/30 hover:bg-accent",
              only.size > 0 && !picked && "text-muted-foreground opacity-70")}>
            <TypeDot type={types[0]} />
            {label} <span className="text-muted-foreground tabular-nums">{counts.get(id)}</span>
          </button>
        );
      })}
    </div>
  );
}

export function DocumentFilter({ spaceId, value, onChange }: {
  spaceId: SpaceId;
  value: string | null;
  onChange: (documentId: string | null) => void;
}) {
  const active = useQuery({
    queryKey: queryKeys.documents.list("graph-filter", spaceId),
    // shortcut: the picker lists 100 active documents; use server search for larger spaces.
    queryFn: () => api<Page<KnowledgeDocument>>(documentsPath({ statuses: ["indexed"], space: spaceId, pageSize: 100 })),
  });
  const items = active.data?.items ?? [];
  const names: Record<string, string> = { all: "All documents", ...Object.fromEntries(items.map((d) => [d.id, d.filename])) };
  const name = value ? names[value] ?? "1 document" : names.all;
  return (
    <div className="flex w-34 shrink-0 items-center gap-1 sm:w-66" data-slot="document-scope">
      <span className="flex size-8 shrink-0 items-center justify-center">
        {value && <Button variant="ghost" size="icon-sm" aria-label="Back to full graph" title="Back to full graph"
          onClick={() => onChange(null)}>
          <ArrowLeft aria-hidden />
        </Button>}
      </span>
      <Select value={value ?? "all"} items={names}
        onOpenChange={(open) => { if (open && active.error) void active.refetch(); }}
        onValueChange={(next) => onChange(!next || next === "all" ? null : String(next))}>
        <SelectTrigger aria-label={`Document scope: ${name}`} title={name}
          className={cn("min-w-0 flex-1", value && "border-primary/30 bg-accent text-accent-foreground")}>
          <ListFilter aria-hidden className={cn(value && "max-sm:hidden")} />
          <span className="hidden min-w-0 flex-1 truncate text-left sm:inline">{name}</span>
          {value && <span className="sm:hidden">1</span>}
        </SelectTrigger>
        <SelectContent align="end" alignItemWithTrigger={false} className="w-80 max-w-[calc(100vw-2rem)]">
          <SelectItem value="all">All documents</SelectItem>
          {active.isLoading && <SelectItem value="loading" disabled>Loading documents…</SelectItem>}
          {active.error && <SelectItem value="unavailable" disabled>List unavailable. Reopen to retry.</SelectItem>}
          {items.map((document) => <SelectItem key={document.id} value={document.id}>
            <span className="min-w-0 truncate" title={document.filename}>{document.filename}</span>
          </SelectItem>)}
        </SelectContent>
      </Select>
    </div>
  );
}
