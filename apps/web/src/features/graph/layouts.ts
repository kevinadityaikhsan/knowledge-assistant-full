import type Graph from "graphology";
import forceAtlas2 from "graphology-layout-forceatlas2";

import { relation } from "@/features/graph/relations";
import type { FactPath } from "@/lib/types";

export type Point = { x: number; y: number };

/** A relation's name at the middle of a path edge, between the two entities it links. */
export interface Caption extends Point {
  label: string;
  ends: [string, string];
}

const GOLDEN_ANGLE = 2.399963;
// Path geometry in graph units, with columns far enough apart for their labels.
const PATH_ROW = 1.6;
const PATH_COLUMN = 6;

/** Distinct start positions on a spiral, so the force layout never starts from a tie. */
export function spiral(index: number): Point {
  return { x: Math.sqrt(index) * Math.cos(index * GOLDEN_ANGLE), y: Math.sqrt(index) * Math.sin(index * GOLDEN_ANGLE) };
}

/** Linked things near each other: documents with their entities, or an entity with its neighbours. */
export function hubMap(graph: Graph): void {
  if (graph.order < 2) return;
  forceAtlas2.assign(graph, {
    iterations: 300,
    getEdgeWeight: "weight",
    settings: { ...forceAtlas2.inferSettings(graph), linLogMode: true, gravity: 0.5, scalingRatio: 4 },
  });
}

/** Each path top to bottom and side by side, sharing the two ends above and below them. */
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
          x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, label: relation(fact.predicate).edge,
          ends: [path.entities[step].id, path.entities[step + 1].id],
        });
      }
    });
  }
  return { positions, captions: [...captions.values()] };
}
