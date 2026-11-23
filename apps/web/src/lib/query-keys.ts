import type { QueryClient } from "@tanstack/react-query";

/** TanStack Query keys. Each key starts with the resource it holds, so invalidating that prefix
 * refreshes every view of the resource. */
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
    detail: (id: string) => ["chatrooms", "detail", id],
  },
  messages: { all: ["messages"], room: (roomId: string) => ["messages", roomId] },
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
    graph: (spaceId: string, focus: string | null, depth: string, documentId: string | null) => ["knowledge", "graph", spaceId, focus, depth, documentId],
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

/** Refreshes everything a document change alters: document lists and counts, the knowledge
 * graph, insights, the cited documents' states in answers and views, and the account's quota. */
export function invalidateKnowledge(client: QueryClient): Promise<unknown> {
  return Promise.all(
    [queryKeys.documents.all, queryKeys.spaces, queryKeys.knowledge.all, queryKeys.insights.all,
      queryKeys.messages.all, queryKeys.visualizations.all, queryKeys.me]
      .map((queryKey) => client.invalidateQueries({ queryKey })),
  );
}
