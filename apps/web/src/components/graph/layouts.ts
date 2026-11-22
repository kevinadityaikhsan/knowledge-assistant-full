import type Graph from "graphology";
import forceAtlas2 from "graphology-layout-forceatlas2";

import { RELATIONS, relation } from "@/components/graph/relations";
import type { FactPath, GraphEdge, GraphNode } from "@/lib/types";

export type Point = { x: number; y: number };
type Side = "left" | "right";

/** Text over the canvas: a relation's heading above its group in the lanes, or a relation's name
 * at the middle of an edge on a path. */
export interface Caption extends Point {
  label: string;
  kind: "header" | "edge";
  /** The entities an edge caption sits between. */
  ends?: [string, string];
}

const ORDER = Object.keys(RELATIONS);
const GOLDEN_ANGLE = 2.399963;
// Lane geometry in graph units: one row per entity, columns far enough apart for their labels.
const ROW = 1;
const HEADER = 0.9;
const GROUP_GAP = 0.7;
const COLUMN = 7;
const PATH_ROW = 1.6;
const PATH_COLUMN = 6;

function rank(predicate: string): number {
  const index = ORDER.indexOf(predicate);
  return index < 0 ? ORDER.length : index;
}

/** Distinct start positions on a spiral, so the force layout never starts from a tie. */
export function spiral(index: number): Point {
  return { x: Math.sqrt(index) * Math.cos(index * GOLDEN_ANGLE), y: Math.sqrt(index) * Math.sin(index * GOLDEN_ANGLE) };
}

/** Documents as hubs with their entities around them; entities two documents share settle between. */
export function hubMap(graph: Graph): void {
  if (graph.order < 2) return;
  forceAtlas2.assign(graph, {
    iterations: 300,
    getEdgeWeight: "weight",
    settings: { ...forceAtlas2.inferSettings(graph), linLogMode: true, gravity: 0.5, scalingRatio: 4 },
  });
}

interface Neighbour {
  id: string;
  side: Side;
  predicate: string;
  degree: number;
  name: string;
}

/** Which side each neighbour of the focus sits on, and the relation it is grouped under. */
function neighbours(nodes: GraphNode[], edges: GraphEdge[], focus: string): Neighbour[] {
  const facts = new Map<string, { in: number; out: number; inPredicates: string[]; outPredicates: string[] }>();
  for (const edge of edges) {
    const outgoing = edge.source === focus;
    const other = outgoing ? edge.target : edge.source;
    if (!outgoing && edge.target !== focus) continue;
    const entry = facts.get(other) ?? { in: 0, out: 0, inPredicates: [], outPredicates: [] };
    if (outgoing) {
      entry.out += edge.facts;
      entry.outPredicates.push(...edge.predicates);
    } else {
      entry.in += edge.facts;
      entry.inPredicates.push(...edge.predicates);
    }
    facts.set(other, entry);
  }
  return nodes.flatMap((node) => {
    const entry = facts.get(node.id);
    if (!entry || node.id === focus) return [];
    const side: Side = entry.in > entry.out ? "left" : "right";
    const predicates = side === "left" ? entry.inPredicates : entry.outPredicates;
    const predicate = [...predicates].sort((a, b) => rank(a) - rank(b))[0];
    return [{ id: node.id, side, predicate, degree: node.degree, name: node.name }];
  });
}

/** Stacks one side's groups top to bottom, centred on the focus. */
function stack(items: Neighbour[], side: Side, positions: Map<string, Point>, headers: Caption[]) {
  const groups = new Map<string, Neighbour[]>();
  for (const item of [...items].sort((a, b) => rank(a.predicate) - rank(b.predicate) || b.degree - a.degree || a.name.localeCompare(b.name))) {
    groups.set(item.predicate, [...(groups.get(item.predicate) ?? []), item]);
  }
  const x = side === "left" ? -COLUMN : COLUMN;
  const placed: { id: string; y: number }[] = [];
  const titles: Caption[] = [];
  let cursor = 0;
  for (const [predicate, members] of groups) {
    const words = relation(predicate);
    titles.push({ x, y: cursor, label: side === "left" ? words.incoming : words.outgoing, kind: "header" });
    cursor -= HEADER;
    for (const member of members) {
      placed.push({ id: member.id, y: cursor });
      cursor -= ROW;
    }
    cursor -= GROUP_GAP;
  }
  // Graph y grows upwards, so the first group sits at the top once the stack is centred.
  const shift = -(cursor + GROUP_GAP + ROW) / 2;
  placed.forEach(({ id, y }) => positions.set(id, { x, y: y + shift }));
  titles.forEach((title) => headers.push({ ...title, y: title.y + shift }));
}

/** Entities further out (expanded neighbours' own links) beside the neighbour they hang from. */
function outerColumns(nodes: GraphNode[], edges: GraphEdge[], positions: Map<string, Point>) {
  const outer = nodes.filter((node) => !positions.has(node.id));
  const wanted = new Map<string, Point>();
  for (const node of outer) {
    const parents = edges
      .flatMap((edge) => (edge.source === node.id ? [edge.target] : edge.target === node.id ? [edge.source] : []))
      .map((id) => positions.get(id))
      .filter((point): point is Point => point !== undefined && point.x !== 0);
    const parent = parents[0];
    if (parent) wanted.set(node.id, { x: parent.x + Math.sign(parent.x) * COLUMN, y: parent.y });
  }
  for (const x of new Set([...wanted.values()].map((point) => point.x))) {
    const column = [...wanted.entries()].filter(([, point]) => point.x === x).sort((a, b) => b[1].y - a[1].y);
    let floor = Infinity;
    for (const [id, point] of column) {
      const y = Math.min(point.y, floor - ROW);
      positions.set(id, { x, y });
      floor = y;
    }
  }
  // Anything with no placed neighbour waits below the focus rather than on top of it.
  outer.filter((node) => !positions.has(node.id)).forEach((node, index) => positions.set(node.id, { x: 0, y: -2 - index * ROW }));
}

/** Lanes around the focus: entities whose facts point at it on the left, those it points at on
 * the right, each side grouped by relation; entities one step further out beside their neighbour. */
export function lanes(nodes: GraphNode[], edges: GraphEdge[], focus: string): { positions: Map<string, Point>; headers: Caption[] } {
  const positions = new Map<string, Point>([[focus, { x: 0, y: 0 }]]);
  const headers: Caption[] = [];
  const near = neighbours(nodes, edges, focus);
  for (const side of ["left", "right"] as const) {
    stack(near.filter((item) => item.side === side), side, positions, headers);
  }
  outerColumns(nodes, edges, positions);
  return { positions, headers };
}

/** Each path top to bottom, side by side, the two ends shared above and below them; every fact's
 * relation named at the middle of its edge. */
export function pathColumns(paths: FactPath[]): { positions: Map<string, Point>; captions: Caption[] } {
  const positions = new Map<string, Point>();
  const centre = ((paths.length - 1) * PATH_COLUMN) / 2;
  paths.forEach((path, column) =>
    path.entities.forEach((entity, step) => {
      const end = step === 0 || step === path.entities.length - 1;
      if (!positions.has(entity.id)) positions.set(entity.id, { x: end ? centre : column * PATH_COLUMN, y: -step * PATH_ROW });
    }),
  );
  const captions = new Map<string, Caption>();
  for (const path of paths) {
    path.facts.forEach((fact, step) => {
      const [a, b] = [positions.get(path.entities[step].id), positions.get(path.entities[step + 1].id)];
      const key = `${path.entities[step].id}>${path.entities[step + 1].id}`;
      if (a && b && !captions.has(key)) {
        captions.set(key, {
          x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, label: relation(fact.predicate).edge, kind: "edge",
          ends: [path.entities[step].id, path.entities[step + 1].id],
        });
      }
    });
  }
  return { positions, captions: [...captions.values()] };
}
