"use client";

import { type UseQueryResult, useQueries, useQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronRight, ListFilter, Route } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo, useState } from "react";

import { documentsPath } from "@/components/documents/views";
import { FAMILIES, familyOf, useGraphPalette } from "@/components/graph/colors";
import { EntityPanel } from "@/components/graph/entity-panel";
import { EntitySearch } from "@/components/graph/entity-search";
import { useNodeIcons } from "@/components/graph/icons";
import type { GraphMode, HubInfo } from "@/components/graph/knowledge-graph";
import { ConnectButton, PathPanel, usePaths } from "@/components/graph/path-finder";
import { RuleFilter, RuleTables, type TableKind } from "@/components/graph/rule-tables";
import { StartHere } from "@/components/graph/start-here";
import { TypeDot } from "@/components/graph/type-dot";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api } from "@/lib/api";
import { useSpaces } from "@/lib/catalogs";
import { useMediaQuery } from "@/lib/use-media-query";
import type { EntityRef, FactPath, GraphData, GraphEdge, GraphNode, KnowledgeDocument, Page, PathResult, SpaceId, SpaceOverview } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

const KnowledgeGraph = dynamic(() => import("@/components/graph/knowledge-graph"), { ssr: false });
const NO_PATHS: FactPath[] = [];
const VIEWS = [
  { value: "map", label: "Map" },
  { value: "roles", label: "Roles" },
  { value: "rules", label: "Rules" },
] as const;
type View = "map" | TableKind;
const DEPTHS = [
  { value: "1", label: "Neighbours" },
  { value: "2", label: "2 steps" },
];
const COMPACT = "(max-width: 1023px)";
// Narrow screens show the map and details one at a time.
const COMPACT_VIEWS = [
  { value: "map", label: "Map" },
  { value: "details", label: "Details" },
  { value: "roles", label: "Roles" },
  { value: "rules", label: "Rules" },
] as const;
type Pane = "map" | "details";
const TRAIL = 4;
const EMPTY: GraphData = { nodes: [], edges: [], documents: [] };

function merge(parts: GraphData[]): GraphData {
  const nodes = new Map<string, GraphNode>();
  const edges = new Map<string, GraphEdge>();
  const documents = new Map<string, GraphData["documents"][number]>();
  for (const part of parts) {
    part.nodes.forEach((node) => nodes.set(node.id, node));
    part.edges.forEach((edge) => edges.set(`${edge.source}>${edge.target}`, edge));
    part.documents.forEach((doc) => documents.set(doc.id, doc));
  }
  return { nodes: [...nodes.values()], edges: [...edges.values()], documents: [...documents.values()] };
}

/** The expanded neighbourhoods as one graph; TanStack keeps the result stable while they are. */
function combineExpansions(results: UseQueryResult<GraphData>[]): GraphData {
  return merge(results.map((result) => result.data ?? EMPTY));
}

/** The entities and facts of the found paths as a graph. */
function pathGraph(result: PathResult | undefined): GraphData {
  if (!result) return EMPTY;
  const nodes = new Map<string, GraphNode>();
  const edges = new Map<string, GraphEdge>();
  for (const path of result.paths) {
    path.entities.forEach((entity) => nodes.set(entity.id, { ...entity, degree: 0, document_ids: [] }));
    for (const fact of path.facts) {
      if (!fact.object) continue;
      const key = `${fact.subject.id}>${fact.object.id}`;
      const edge = edges.get(key) ?? { source: fact.subject.id, target: fact.object.id, predicates: [], facts: 0 };
      if (!edge.predicates.includes(fact.predicate)) edge.predicates.push(fact.predicate);
      edge.facts += 1;
      edges.set(key, edge);
    }
  }
  return { nodes: [...nodes.values()], edges: [...edges.values()], documents: [] };
}

/** What pressing a legend family does, for its tooltip. */
function legendHint(name: string, picked: boolean, only: Set<string>): string {
  if (!only.size) return `Show only ${name}`;
  if (!picked) return `Also show ${name}`;
  return only.size === 1 ? "Show every family again" : `Stop showing ${name}`;
}

/** The legend's families double as a filter: the picked families show alone, and with none picked
 * every family shows. */
function Legend({ nodes, only, hubs, onPick }: {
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

function DocumentFilter({ spaceId, value, onChange }: {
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

/** One space's graph at a time: its trail, legend and filters start afresh in another space. */
export function GraphPage() {
  const { spaceId } = useParams<{ spaceId: SpaceId }>();
  return <SpaceGraph key={spaceId} spaceId={spaceId} />;
}

function SpaceGraph({ spaceId }: { spaceId: SpaceId }) {
  const spaces = useSpaces();
  const names = Object.fromEntries((spaces.data ?? []).map(({ id, name }) => [id, name]));
  const router = useRouter();
  const searchParams = useSearchParams();
  // Narrow screens open on the tables.
  const compact = useMediaQuery(COMPACT);
  const focus = searchParams.get("entity");
  const selected = searchParams.get("with");
  const highlight = searchParams.get("fact");
  const documentId = searchParams.get("document");
  const from = searchParams.get("from");
  const to = searchParams.get("to");
  const depth = searchParams.get("depth") ?? "1";
  const expanded = useMemo(() => (searchParams.get("expand") ?? "").split(",").filter(Boolean), [searchParams]);
  const mode: GraphMode = from && to ? "path" : focus ? "focus" : "overview";
  // An entity or connection link opens the map even on a narrow screen.
  const view = (searchParams.get("view") as View | null) ?? (compact && mode === "overview" ? "rules" : "map");
  const [picked, setPicked] = useState<string[]>([]);
  const [filter, setFilter] = useState("");
  const [trail, setTrail] = useState<EntityRef[]>([]);
  // The connection an entity was opened from, so the trail leads back to it.
  const [origin, setOrigin] = useState<{ from: string; to: string; label: string } | null>(null);
  // Narrow screens show map and details separately, opening details when an item is selected.
  const [chosenPane, setChosenPane] = useState<{ key: string; pane: Pane } | null>(null);
  const palette = useGraphPalette();
  const icons = useNodeIcons();

  const navigate = useCallback(
    (changes: Record<string, string | null>) => {
      const params = new URLSearchParams(searchParams);
      for (const [key, value] of Object.entries(changes)) {
        if (value) params.set(key, value);
        else params.delete(key);
      }
      router.push(`/graph/${spaceId}${params.size ? `?${params}` : ""}`);
    },
    [router, searchParams, spaceId],
  );

  const overview = useQuery({
    queryKey: queryKeys.knowledge.overview(spaceId),
    queryFn: () => api<SpaceOverview>(`/spaces/${spaceId}/overview`),
    enabled: view === "map",
  });
  const graph = useQuery({
    queryKey: queryKeys.knowledge.graph(spaceId, focus, depth, documentId),
    queryFn: () => {
      const params = new URLSearchParams(focus ? { entity: focus, depth } : {});
      if (documentId) params.set("document_id", documentId);
      return api<GraphData>(`/spaces/${spaceId}/graph?${params}`);
    },
    enabled: view === "map" && mode !== "path",
  });
  const expansion = useQueries({
    combine: combineExpansions,
    queries: expanded.map((id) => ({
      queryKey: queryKeys.knowledge.graph(spaceId, id, "1", documentId),
      queryFn: () => {
        const params = new URLSearchParams({ entity: id, depth: "1" });
        if (documentId) params.set("document_id", documentId);
        return api<GraphData>(`/spaces/${spaceId}/graph?${params}`);
      },
      enabled: view === "map" && mode === "focus",
    })),
  });
  const paths = usePaths(spaceId, from, to, documentId);

  const data = useMemo(
    () => (mode === "path" ? pathGraph(paths.data) : merge([graph.data ?? EMPTY, expansion])),
    [mode, paths.data, graph.data, expansion],
  );
  const families = useMemo(() => new Set<string>(data.nodes.map((node) => familyOf(node.type).id)), [data.nodes]);
  // The families picked in the legend that this graph has; with none, every family shows.
  const only = useMemo(() => new Set(picked.filter((id) => families.has(id))), [picked, families]);
  const shown = useMemo(() => {
    if (!only.size) return data;
    const nodes = data.nodes.filter((node) => node.id === focus || only.has(familyOf(node.type).id));
    const ids = new Set(nodes.map((node) => node.id));
    return { ...data, nodes, edges: data.edges.filter((edge) => ids.has(edge.source) && ids.has(edge.target)) };
  }, [data, focus, only]);
  const hubs = useMemo(
    () => Object.fromEntries((overview.data?.documents ?? []).map((doc) => [doc.id, { filename: doc.filename, summary: doc.summary, facts: doc.facts } satisfies HubInfo])),
    [overview.data],
  );
  const centre = data.nodes.find((node) => node.id === focus);
  const paneKey = `${mode}:${focus}:${from}:${to}`;
  const pane: Pane = chosenPane?.key === paneKey ? chosenPane.pane : mode === "overview" ? "map" : "details";
  const showMap = !compact || pane === "map";
  const showDetails = !compact || pane === "details";

  const [connecting, setConnecting] = useState(false);

  /** Opens an entity in the lanes; the one left behind joins the trail. */
  function open(id: string) {
    if (mode === "path" && from && to) {
      setOrigin({ from, to, label: paths.data ? `${paths.data.source.name} → ${paths.data.target.name}` : "Connection" });
    } else if (mode === "overview") {
      setOrigin(null);
    }
    if (!focus) setTrail([]);
    else if (centre && centre.id !== id) {
      setTrail((current) => [...current.filter((entity) => entity.id !== centre.id && entity.id !== id), centre].slice(-TRAIL));
    }
    navigate({ entity: id, with: null, fact: null, expand: null, from: null, to: null, view: "map" });
  }
  const select = (id: string | null) => navigate({ with: id });
  const expand = (id: string) => navigate({ expand: [...new Set([...expanded, id])].join(","), with: null });
  const showDocument = (id: string | null) =>
    navigate({ document: id, entity: null, with: null, fact: null, expand: null, from: null, to: null });
  function find(source: string, target: string) {
    setConnecting(false);
    navigate({ from: source, to: target, entity: null, with: null, expand: null, view: "map" });
  }

  function pick(family: string) {
    const next = only.has(family) ? [...only].filter((id) => id !== family) : [...only, family];
    // Every family picked shows the same as none picked, so the legend starts over.
    setPicked(next.length === families.size ? [] : next);
  }

  const loading = mode === "path" ? paths.isLoading : graph.isLoading;
  const failed = mode === "path" ? paths.error : graph.error;

  return (
    <main className="relative flex min-h-0 min-w-0 flex-1 flex-col">
      <h1 className="sr-only">{names[spaceId]} knowledge graph</h1>
      <div role="group" aria-label="Knowledge graph controls"
        className="flex shrink-0 flex-wrap items-center gap-2 border-b bg-card px-3 py-2 sm:gap-3 sm:px-6">
        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto sm:flex-nowrap sm:gap-3">
          <Select value={spaceId} items={names} onValueChange={(value) => value && router.push(`/graph/${value}?view=${view}`)}>
            <SelectTrigger aria-label="Knowledge space" title={names[spaceId]} className="w-36 shrink-0 sm:w-48"><SelectValue /></SelectTrigger>
            <SelectContent>
              {(spaces.data ?? []).map(({ id, name, indexed_documents }) => (
                <SelectItem key={id} value={id}>
                  <span className="min-w-0 flex-1 truncate">{name}</span>
                  <span className="text-xs text-muted-foreground tabular-nums" aria-label={`${indexed_documents} active documents`}>{indexed_documents}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {compact ? (
            <SegmentedControl label="View" options={[...COMPACT_VIEWS]} value={view === "map" ? pane : view}
              className="max-sm:[&_button]:px-2"
              onChange={(value) => {
                if (value === "map" || value === "details") setChosenPane({ key: paneKey, pane: value });
                navigate({ view: value === "details" ? "map" : value });
              }} />
          ) : (
            <SegmentedControl label="View" options={[...VIEWS]} value={view} onChange={(value) => navigate({ view: value })} />
          )}
        </div>
        <div className="flex min-w-0 flex-1 items-center gap-2 max-lg:basis-full sm:gap-3">
          {view === "map" ? (
            <EntitySearch spaceId={spaceId} onSelect={(entity) => open(entity.id)}
              onFact={(fact) => navigate({ entity: fact.subject.id, fact: fact.id, with: null, expand: null, from: null, to: null, view: "map" })}
              className="min-w-0 flex-1 sm:max-w-sm" />
          ) : (
            <RuleFilter spaceId={spaceId} documentId={documentId} kind={view} value={filter} onChange={setFilter}
              className="min-w-0 flex-1 sm:max-w-sm" />
          )}
          <DocumentFilter spaceId={spaceId} value={documentId} onChange={(id) => {
            if (!id) setChosenPane(null);
            showDocument(id);
          }} />
          {view === "map" && <ConnectButton spaceId={spaceId} from={centre ?? null} open={connecting}
            onOpenChange={setConnecting} onFind={find} className="shrink-0" />}
        </div>
      </div>

      {view === "map" && mode !== "overview" && (
        <nav aria-label="Graph position" className="flex shrink-0 flex-wrap items-center gap-3 border-b bg-card px-4 py-2 text-sm sm:px-6">
          <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-1.5 gap-y-1 max-lg:order-last max-lg:basis-full">
            <button type="button" onClick={() => navigate({ entity: null, with: null, fact: null, expand: null, from: null, to: null })}
              className="flex items-center gap-1 rounded-md text-muted-foreground hover:text-foreground pointer-coarse:py-1.5">
              <ArrowLeft aria-hidden className="size-3.5" /> Overview
            </button>
            {mode === "focus" && origin && (
              <span className="flex min-w-0 items-center gap-1.5">
                <ChevronRight aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
                <button type="button" title="Back to this connection"
                  onClick={() => navigate({ from: origin.from, to: origin.to, entity: null, with: null, fact: null, expand: null })}
                  className="flex min-w-0 items-center gap-1 text-muted-foreground hover:text-foreground pointer-coarse:py-1.5">
                  <Route aria-hidden className="size-3.5 shrink-0" />
                  <span className="max-w-56 truncate">{origin.label}</span>
                </button>
              </span>
            )}
            {mode === "focus" && trail.map((entity) => (
              <span key={entity.id} className="flex min-w-0 items-center gap-1.5">
                <ChevronRight aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
                <button type="button" onClick={() => open(entity.id)} className="max-w-36 truncate text-muted-foreground hover:text-foreground">
                  {entity.name}
                </button>
              </span>
            ))}
            <ChevronRight aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
            <span aria-current="page" className="min-w-0 truncate font-medium">
              {mode === "path" ? "Connection" : (centre?.name ?? "…")}
            </span>
          </span>
          {mode === "focus" && showMap && (
            <SegmentedControl label="Show" options={DEPTHS} value={depth} onChange={(value) => navigate({ depth: value === "1" ? null : value })} />
          )}
        </nav>
      )}

      {/* Wide screens put the map and the details side by side; tables take the whole width. */}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className={cn("relative flex min-h-0 min-w-0 flex-1 flex-col bg-card", view === "map" && !showMap && "hidden")}>
          {view === "map" && failed && <div className="shrink-0 p-4"><QueryError error={failed}
            retry={() => void (mode === "path" ? paths.refetch() : graph.refetch())} /></div>}
          {view !== "map" ? (
            <RuleTables spaceId={spaceId} documentId={documentId} kind={view} filter={filter} onOpen={open} />
          ) : !showMap ? null : shown.nodes.length > 0 || shown.documents.length > 0 ? (
            <>
              <Legend nodes={data.nodes} only={only} hubs={mode === "overview"} onPick={pick} />
              <div className="relative min-h-0 flex-1">
                <KnowledgeGraph data={shown} palette={palette} icons={icons} mode={mode} focus={focus} selected={selected}
                  paths={paths.data?.paths ?? NO_PATHS} hubs={hubs} compact={compact} onOpen={open} onSelect={select} onDocument={showDocument} />
                {mode === "focus" && centre && shown.nodes.length === 1 && (
                  <p className="pointer-events-none absolute inset-x-4 bottom-20 text-center text-sm text-muted-foreground">
                    {data.nodes.length > 1 ? "The families picked in the legend hide its links." : `${centre.name} isn't linked to other entities.`}
                  </p>
                )}
              </div>
            </>
          ) : failed ? null : (
            <div className="grid justify-items-center gap-3 p-10 text-center text-sm text-muted-foreground">
              <p>
              {loading
                ? "Loading…"
                : mode === "path"
                    ? documentId ? "No chain of facts links these two in this document." : "No chain of facts links these two."
                    : documentId
                      ? "This document has no entities in the graph."
                      : "No entities yet. They appear once documents in this space are indexed."}
              </p>
              {!loading && mode === "overview" && !documentId && (spaces.data ?? []).some((space) => space.indexed_documents > 0) && (
                <div className="flex flex-wrap justify-center gap-2" aria-label="Spaces with documents">
                  {(spaces.data ?? []).filter((space) => space.indexed_documents > 0).map((space) => (
                    <Link key={space.id} href={`/graph/${space.id}?view=map`} className="rounded-md border px-3 py-2 font-medium text-foreground hover:bg-accent">
                      {space.name} <span className="text-muted-foreground tabular-nums">({space.indexed_documents})</span>
                    </Link>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
        {view === "map" && showDetails && (
          // Relative positioning keeps screen-reader text within the panel's scroll area.
          <aside className="relative min-h-0 flex-1 overflow-y-auto bg-sidebar p-4 lg:w-96 lg:flex-none lg:border-l">
            {mode === "path" && from && to ? (
              <PathPanel spaceId={spaceId} from={from} to={to} documentId={documentId} onOpen={open} onClear={() => navigate({ from: null, to: null })} />
            ) : focus ? (
              <EntityPanel spaceId={spaceId} entityId={focus} documentId={documentId} selected={selected} highlight={highlight}
                selectedRef={data.nodes.find((node) => node.id === selected) ?? null}
                onOpen={open} onSelect={select} onExpand={expand} onFind={find} onConnect={() => setConnecting(true)} />
            ) : (
              <div className="grid gap-4">
                {overview.error && <QueryError error={overview.error} retry={() => void overview.refetch()} />}
                {(overview.data || !overview.error) && <StartHere spaceId={spaceId} overview={overview.data} nodes={data.nodes} documentId={documentId}
                  onDocument={showDocument} onOpen={open} />}
              </div>
            )}
          </aside>
        )}
      </div>
    </main>
  );
}
