import type { UseQueryResult } from "@tanstack/react-query";

import type { GraphData, GraphEdge, GraphNode, PathResult } from "@/lib/types";

export const EMPTY: GraphData = { nodes: [], edges: [], documents: [] };

export function merge(parts: GraphData[]): GraphData {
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

/** The expanded neighbourhoods as one graph, stable while they are. */
export function combineExpansions(results: UseQueryResult<GraphData>[]): GraphData {
  return merge(results.map((result) => result.data ?? EMPTY));
}

/** The entities and facts of the found paths as a graph. */
export function pathGraph(result: PathResult | undefined): GraphData {
  if (!result) return EMPTY;
  const nodes = new Map<string, GraphNode>();
  const edges = new Map<string, GraphEdge>();
  for (const path of result.paths) {
    path.entities.forEach((entity) => nodes.set(entity.id, { ...entity, degree: 0, document_ids: [] }));
    for (const fact of path.facts) {
      if (!fact.object) continue;
      const key = `${fact.subject.id}>${fact.object.id}`;
      const edge = edges.get(key) ?? { source: fact.subject.id, target: fact.object.id, actions: [], forces: [], facts: 0 };
      if (!edge.actions.includes(fact.action)) edge.actions.push(fact.action);
      if (!edge.forces.includes(fact.force)) edge.forces.push(fact.force);
      edge.facts += 1;
      edges.set(key, edge);
    }
  }
  return { nodes: [...nodes.values()], edges: [...edges.values()], documents: [] };
}
