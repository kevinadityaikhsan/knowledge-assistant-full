import type { Page } from "@playwright/test";
import { PDFDocument } from "pdf-lib";

import type { GraphResponse, KnowledgeDocument, Me, SpaceOverview, UsageReport } from "../src/lib/types";

const date = "2026-10-27T00:00:00Z";
const actor = { user_id: "admin", name: "Admin" };
export const document: KnowledgeDocument = {
  id: "document", space_id: "finance", filename: "Policy.pdf", source_format: "pdf",
  original_available: false, previous_versions: [],
  size_bytes: 100, page_count: 1, summary: "A sample policy.", language: "en", questions: [],
  knowledge: { entities: 40, facts: 40, merged: 0, rejected: {} }, status: "indexed",
  status_history: [{ status: "indexed", at: date, by: actor, note: null }],
  uploaded_by: actor, uploaded_at: date, reviewed_by: actor, reviewed_at: date,
  review_note: null, replaced_by: null, replaced_at: null, would_replace: [], changes: null,
  processing: { stage: null, progress: null, queue_position: null, attempts: 1,
    queued_at: date, started_at: date, finished_at: date, duration_ms: 1, error: null, stages: [] },
};
const me: Me = {
  user: { id: "admin", name: "Admin", email: "admin@example.com", group_id: "default",
    role: "admin", must_change_password: false, suggestion_language: "auto", created_at: date },
  quota: { active_chatrooms: 0, pending_uploads: 0, max_pending_uploads: null },
  usage_today: { cost_usd: 0, limit_usd: null, resets_at: date },
  usage_total: { cost_usd: 0, input_tokens: 0, output_tokens: 0 }, chat_language: "en",
};
const graph: GraphResponse = {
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

const totals = { questions: 12, full: 9, partial: 2, none: 1, people: 4, helpful: 3, unhelpful: 1 };
const usage: UsageReport = {
  ...totals, previous: { ...totals, questions: 8 },
  daily: ["2026-11-29", "2026-11-30"].map((day) => ({ date: day, questions: 6, full: 4, partial: 1, none: 1 })),
  documents: [{ id: document.id, filename: document.filename, answers: 7 }],
  unused_documents: [{ id: "other", filename: "Other.pdf" }],
};

export async function mockApi(page: Page) {
  const state = { failure: "", document, me };
  await page.route("**/api/copilotkit", async (route) => {
    if (route.request().postDataJSON()?.method !== "info") return route.fulfill({ status: 503, json: { error: "No chat run fixture" } });
    return route.fulfill({ json: { version: "1.87.1", mode: "sse", agents: { default: { name: "default", description: "Document assistant", className: "HttpAgent" } }, openGenerativeUIEnabled: true, telemetryDisabled: true } });
  });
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
    else if (path === "/me" && route.request().method() === "PATCH") {
      const { suggestion_language } = route.request().postDataJSON();
      state.me = { ...state.me, user: { ...state.me.user, suggestion_language },
        chat_language: suggestion_language === "auto" ? state.me.chat_language : suggestion_language };
      result = state.me;
    } else if (path === "/me") result = state.me;
    else if (path === "/me/memories") result = { items: [], total: 0, page: 1, page_size: 10, enabled: true, limit: 100 };
    else if (path === "/chat-sections") result = { items: [] };
    else if (path === "/chatrooms") result = { items: [], has_more: false };
    else if (path === "/groups") result = [{ id: "default", name: "Default", description: "Users" }];
    else if (path === "/spaces") result = [{ id: "default", name: "Default", description: "Documents", indexed_documents: 0 }, { id: "finance", name: "Finance", description: "Finance", indexed_documents: 1 }, { id: "hr", name: "HR", description: "HR", indexed_documents: 0 }, { id: "marketing", name: "Marketing", description: "Marketing", indexed_documents: 0 }];
    else if (path === "/documents") {
      const statuses = url.searchParams.getAll("status");
      const items = !statuses.length || statuses.includes(state.document.status) ? [state.document] : [];
      result = { items, page: 1, page_size: 100, total: items.length };
    } else if (path === "/documents/document") result = state.document;
    else if (path === "/documents/document/deactivate") result = { ...document, status: "inactive" };
    else if (path.endsWith("/graph")) result = graph;
    else if (path.endsWith("/overview")) result = overview;
    else if (path === "/insights/usage") result = usage;
    else if (path.startsWith("/insights/")) result = [];
    else if (path.endsWith("/facts/counts")) result = { responsible_for: 2, has_value: 1 };
    else if (path.endsWith("/facts") || path.endsWith("/entities")) result = [];
    else return route.fulfill({ status: 404, json: { error: { code: "NOT_FOUND", message: "No fixture for this request." } } });
    return route.fulfill({ json: result });
  });
  return state;
}


export function aguiStream(text: string, complete = true) {
  const events: Record<string, unknown>[] = [
    { type: "RUN_STARTED", threadId: "room", runId: "fixture" },
    { type: "CUSTOM", name: "accepted", value: { user_message_id: "question" } },
    { type: "TEXT_MESSAGE_START", messageId: "response", role: "assistant" },
    { type: "TEXT_MESSAGE_CONTENT", messageId: "response", delta: text },
  ];
  if (complete) events.push(
    { type: "TEXT_MESSAGE_END", messageId: "response" },
    { type: "CUSTOM", name: "done", value: { user_message_id: "question", message_id: "answer", status: "completed" } },
    { type: "RUN_FINISHED", threadId: "room", runId: "fixture" },
  );
  return events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("");
}

export async function mockRooms<T extends { id: string }>(page: Page, items: T[]) {
  await page.route(/\/api\/v1\/chatrooms(?:\?.*)?$/, (route) => route.fulfill({ json: { items, has_more: false } }));
  await page.route(/\/api\/v1\/chatrooms\/[^/?]+$/, (route) => {
    const room = items.find((item) => route.request().url().endsWith(`/chatrooms/${item.id}`));
    return room ? route.fulfill({ json: room }) : route.fulfill({ status: 404, json: { error: { code: "NOT_FOUND", message: "Chat not found." } } });
  });
}

/** A PDF with one line of text to a page, served where a document's file link points. */
export async function mockPdf(page: Page, pages: string[]) {
  const pdf = await PDFDocument.create();
  for (const text of pages) pdf.addPage([595, 842]).drawText(text, { x: 60, y: 420, size: 14 });
  const body = Buffer.from(await pdf.save());
  await page.route("**/api/v1/documents/document/file-link?**", (route) => route.fulfill({ json: { url: "/policy-file.pdf#page=2" } }));
  await page.route("**/policy-file.pdf", (route) => route.fulfill({ contentType: "application/pdf", body }));
}
