import type { QueryClient } from "@tanstack/react-query";

/** TanStack Query keys, each starting with its resource so one prefix refreshes every view. */
export const queryKeys = {
  me: ["me"],
  spaces: ["spaces"],
  groups: ["groups"],
  users: { all: ["users"], page: (query: string, page: number) => ["users", query, page] },
  personalMemories: { all: ["personal-memories"], page: (page: number) => ["personal-memories", page] },
  chatSections: ["chat-sections"],
  chatrooms: {
    all: ["chatrooms"],
    lists: ["chatrooms", "section"],
    section: (sectionId: string) => ["chatrooms", "section", sectionId],
    search: (words: string) => ["chatrooms", "section", "search", words],
    detail: (id: string) => ["chatrooms", "detail", id],
  },
  messages: {
    all: ["messages"],
    room: (roomId: string) => ["messages", roomId],
    proof: (messageId: string, source: number, claims: string[]) => ["proof", messageId, source, claims],
  },
  visualizations: {
    all: ["visualizations"],
    room: (roomId: string) => ["visualizations", "room", roomId],
    // Under the room, so a change to the room's views refreshes its version lists too.
    versions: (roomId: string, id: string) => ["visualizations", "room", roomId, "versions", id],
    detail: (id: string) => ["visualizations", "detail", id],
  },
  documents: {
    all: ["documents"],
    /** A document list, named by the view that shows it, with the filters it requests. */
    list: (name: string, ...filters: unknown[]) => ["documents", "list", name, ...filters],
    detail: (id: string) => ["documents", "detail", id],
  },
  /** Signed file links expire, so they stay outside the document data. */
  fileLink: (documentId: string, page: number) => ["file-link", documentId, page],
  knowledge: {
    all: ["knowledge"],
    /** A graph request, keyed by the query string it sends so that different requests never share data. */
    graph: (spaceId: string, query: string) => ["knowledge", "graph", spaceId, query],
    facts: (spaceId: string, scope: string, documentId: string | null) => ["knowledge", "facts", spaceId, scope, documentId],
    entity: (spaceId: string, entityId: string, documentId: string | null) => ["knowledge", "entity", spaceId, entityId, documentId],
    paths: (spaceId: string, from: string | null, to: string | null, documentId: string | null) => ["knowledge", "paths", spaceId, from, to, documentId],
    overview: (spaceId: string) => ["knowledge", "overview", spaceId],
    entitySearch: (spaceId: string, query: string) => ["knowledge", "entity-search", spaceId, query],
    factSearch: (spaceId: string, query: string) => ["knowledge", "fact-search", spaceId, query],
    entityNames: (spaceId: string) => ["knowledge", "entity-names", spaceId],
  },
  insights: {
    all: ["insights"],
    gaps: (space: string) => ["insights", "gaps", space],
    rated: (space: string, rating: string) => ["insights", "rated", space, rating],
    conflicts: { all: ["insights", "conflicts"], list: (space: string, status: string) => ["insights", "conflicts", space, status] },
  },
};

/** Refreshes everything a document change alters, from document lists to the account's quota. */
export function invalidateKnowledge(client: QueryClient): Promise<unknown> {
  return Promise.all(
    [queryKeys.documents.all, queryKeys.spaces, queryKeys.knowledge.all, queryKeys.insights.all,
      queryKeys.messages.all, queryKeys.visualizations.all, queryKeys.me]
      .map((queryKey) => client.invalidateQueries({ queryKey })),
  );
}

/** The query string of a graph request, which is also its cache key. */
export function graphQuery({ entity, depth, documentId, limit }: {
  entity?: string | null; depth?: string; documentId?: string | null; limit?: number;
}): string {
  const params = new URLSearchParams();
  if (entity) params.set("entity", entity);
  if (entity && depth) params.set("depth", depth);
  if (documentId) params.set("document_id", documentId);
  if (limit) params.set("limit", String(limit));
  return params.toString();
}
