import Graph from "graphology";

import { type GraphPalette, familyOf } from "@/features/graph/colors";
import type { NodeIcons } from "@/features/graph/icons";
import { type Caption, type Point, hubMap, pathColumns, spiral } from "@/features/graph/layouts";
import { relation } from "@/features/graph/relations";
import type { FactPath, GraphData } from "@/lib/types";

export type GraphMode = "overview" | "focus" | "path";

/** What the hover card shows about a document hub. */
export interface HubInfo {
  filename: string;
  summary: string | null;
  facts: number;
}

export interface GraphProps {
  data: GraphData;
  palette: GraphPalette;
  icons: NodeIcons | null;
  mode: GraphMode;
  /** The entity whose neighbourhood is shown. */
  focus: string | null;
  /** A picked neighbour, whose facts with the focus the panel shows. */
  selected: string | null;
  paths: FactPath[];
  hubs: Record<string, HubInfo>;
  /** Compact spacing, with below-node labels in the path view. */
  compact: boolean;
  onOpen: (entityId: string) => void;
  onSelect: (entityId: string | null) => void;
  onDocument: (documentId: string) => void;
}

export interface Scene {
  graph: Graph;
  captions: Caption[];
  /** Nodes in reading order for the keyboard: column by column, top to bottom. */
  order: string[];
}

export const HUB = "doc:";

// Icons are only legible on nodes at least this big.
export const ICON_SIZE = 7;

// Long names are cut on the canvas, while the hover card and the panel show them whole.
export const LABEL_CHARS = { overview: 30, focus: 30, path: 34 } as const;

export const COMPACT_CHARS = 16;

// A small graph has room to name every entity, while a big one names larger ones first.
export const SMALL_GRAPH = 60;

export type LabelSide = "left" | "right" | "below";

export function shorten(name: string, chars: number): string {
  return name.length > chars ? `${name.slice(0, chars - 1).trimEnd()}…` : name;
}

export function nodeSize(mode: GraphMode, degree: number, central: boolean): number {
  if (mode === "path") return 10;
  if (central) return 22;
  return 3 + Math.sqrt(degree) * 2.2;
}

export function buildScene(
  { data, palette, icons, mode, focus, paths, hubs, compact }: Omit<GraphProps, "selected" | "onOpen" | "onSelect" | "onDocument">,
): Scene {
  const graph = new Graph();
  const filenames = new Map(data.documents.map((doc) => [doc.id, doc.filename]));
  data.nodes.forEach((node, index) => {
    const shared = node.document_ids.length > 1;
    const size = nodeSize(mode, node.degree, node.id === focus) + (mode === "overview" && shared ? 2 : 0);
    graph.addNode(node.id, {
      label: shorten(node.name, compact && mode === "path" ? COMPACT_CHARS : LABEL_CHARS[mode]),
      name: node.name,
      entityType: node.type,
      // Path results carry no fact counts.
      degree: mode === "path" ? null : node.degree,
      documents: node.document_ids.map((id) => filenames.get(id)).filter(Boolean),
      size,
      color: palette[familyOf(node.type).id],
      type: "pictogram",
      image: icons && size >= ICON_SIZE ? (icons[node.type] ?? icons.concept) : undefined,
      pictoColor: "#ffffff",
      forceLabel: mode === "path" || node.id === focus,
      ...spiral(index),
    });
  });
  for (const edge of data.edges) {
    if (graph.hasNode(edge.source) && graph.hasNode(edge.target) && !graph.hasEdge(edge.source, edge.target)) {
      graph.addEdge(edge.source, edge.target, {
        size: 1 + Math.log1p(edge.facts),
        weight: 2,
        label: edge.predicates.map((predicate) => relation(predicate).edge).join(", "),
      });
    }
  }
  let captions: Caption[] = [];
  let positions: Map<string, Point> | null = null;
  if (mode === "path") {
    ({ positions, captions } = pathColumns(paths));
    // Entities hidden by the legend take their relation names with them.
    captions = captions.filter((caption) => caption.ends.every((id) => graph.hasNode(id)));
  } else if (mode === "focus") {
    hubMap(graph);
  } else {
    // Documents join the overview as hubs tied to the entities they mention.
    for (const doc of data.documents) {
      const info = hubs[doc.id];
      graph.addNode(HUB + doc.id, {
        label: shorten(doc.filename.replace(/\.[a-z0-9]+$/i, ""), LABEL_CHARS.overview),
        name: doc.filename,
        hub: true,
        documentId: doc.id,
        summary: info?.summary ?? null,
        facts: info?.facts ?? null,
        size: 16,
        color: palette.hub,
        type: "pictogram",
        image: icons?.hub,
        pictoColor: palette.hubIcon,
        forceLabel: true,
        ...spiral(graph.order),
      });
    }
    data.nodes.forEach((node) =>
      node.document_ids.forEach((id) => {
        if (graph.hasNode(HUB + id)) graph.addEdge(HUB + id, node.id, { size: 0.6, weight: 1, color: palette.hubEdge, hubEdge: true });
      }),
    );
    hubMap(graph);
  }
  positions?.forEach((point, id) => graph.hasNode(id) && graph.mergeNodeAttributes(id, point));
  if (mode === "path" && compact) graph.forEachNode((node) => graph.setNodeAttribute(node, "labelSide", "below"));
  const order = graph
    .nodes()
    .sort((a, b) => graph.getNodeAttribute(a, "x") - graph.getNodeAttribute(b, "x") || graph.getNodeAttribute(b, "y") - graph.getNodeAttribute(a, "y"));
  return { graph, captions, order };
}
