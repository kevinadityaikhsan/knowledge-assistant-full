import type { Page } from "@playwright/test";

import type { GraphData, KnowledgeDocument, Me, SpaceOverview } from "../src/lib/types";

const date = "2026-10-27T00:00:00Z";
const actor = { user_id: "admin", name: "Admin" };
export const document: KnowledgeDocument = {
  id: "document", space_id: "finance", filename: "Policy.pdf", source_format: "pdf",
  size_bytes: 100, page_count: 1, summary: "A sample policy.", language: "en", questions: [],
  knowledge: { entities: 40, facts: 40, merged: 0, rejected: {} }, status: "indexed",
  status_history: [{ status: "indexed", at: date, by: actor, note: null }],
  uploaded_by: actor, uploaded_at: date, reviewed_by: actor, reviewed_at: date,
  review_note: null, replaced_by: null, replaced_at: null, would_replace: [], changes: null,
  processing: { stage: null, progress: null, queue_position: null, attempts: 1,
    queued_at: date, started_at: date, finished_at: date, duration_ms: 1, error: null, stages: [] },
};
const me: Me = {
  user: { id: "admin", name: "Admin", email: "admin@example.com", department: "finance",
    role: "admin", must_change_password: false, created_at: date },
  quota: { active_chatrooms: 0, max_chatrooms: 5, pending_uploads: 0, max_pending_uploads: null },
  usage_today: { cost_usd: 0, limit_usd: 1, resets_at: date },
  usage_total: { cost_usd: 0, input_tokens: 0, output_tokens: 0 }, chat_language: "en",
};
const graph: GraphData = {
  nodes: Array.from({ length: 40 }, (_, i) => ({ id: `entity-${i}`, name: `Long entity name number ${i}`,
    type: "concept", degree: i % 6 + 1, document_ids: [document.id] })),
  edges: [], documents: [{ id: document.id, filename: document.filename }],
  related_documents: [{ id: "related", filename: "Related policy.pdf", shared_entities: 2 }],
};
const overview: SpaceOverview = {
  language: "en", documents: [{ id: document.id, filename: document.filename,
    summary: document.summary, facts: 40, entities: 40 }],
  facts: 40, entities: 40, shared: [], fact: null, questions: [],
};

export async function mockApi(page: Page) {
  const state = { failure: "", document, me };
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    if ((state.failure === "documents" && path === "/documents") ||
        (state.failure === "facts" && path.endsWith("/facts")) ||
        (state.failure === "graph" && path.endsWith("/graph"))) {
      return route.fulfill({ status: 503, json: { error: {
        code: "UNAVAILABLE", message: "The service is temporarily unavailable.", details: null,
      } } });
    }
    let result: unknown;
    if (path === "/auth/refresh") result = { access_token: "fixture", expires_in: 900, token_type: "bearer" };
    else if (path === "/me") result = state.me;
    else if (path === "/me/memories") result = { items: [], total: 0, page: 1, page_size: 10, enabled: true, limit: 100 };
    else if (path === "/chatrooms") result = { items: [], max_chatrooms: 5 };
    else if (path === "/spaces") result = [{ id: "finance", name: "Finance", description: "Finance", indexed_documents: 1 }];
    else if (path === "/documents") {
      const statuses = url.searchParams.getAll("status");
      const items = !statuses.length || statuses.includes(state.document.status) ? [state.document] : [];
      result = { items, page: 1, page_size: 100, total: items.length };
    } else if (path === "/documents/document") result = state.document;
    else if (path === "/documents/document/deactivate") result = { ...document, status: "inactive" };
    else if (path.endsWith("/graph")) result = graph;
    else if (path.endsWith("/overview")) result = overview;
    else if (path.endsWith("/facts") || path.endsWith("/entities")) result = [];
    else return route.fulfill({ status: 404, json: { error: { code: "NOT_FOUND", message: "No fixture for this request." } } });
    return route.fulfill({ json: result });
  });
  return state;
}
