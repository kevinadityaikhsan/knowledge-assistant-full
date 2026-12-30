import type { ActivityMessage } from "@ag-ui/core";
import type { Message } from "../src/lib/types";
import type { Visualization } from "../src/lib/visualizations";

export const roomId = "111111111111111111111111";
export const answerId = "222222222222222222222222";
export const date = "2026-11-13T00:00:00Z";
export const room = { id: roomId, title: "Revenue explorer", section_id: null, space_ids: ["finance"], documents: [], created_at: date, updated_at: date, last_message_at: date, usage: { cost_usd: 0, input_tokens: 0, output_tokens: 0 } };
const chart = { id: "root", component: "Chart", title: "Revenue by year", chartType: "bar", data: { "@path": "/q1" }, xKey: "period", series: [{ key: "revenue", label: "Revenue (USD)" }], yAxis: { min: 0 }, showValueLabels: true };
const rows = [{ period: "2023", revenue: 1200, revenue_shown: "1,200" }, { period: "2024", revenue: 1400, revenue_shown: "1,400" }];
const table = [{ period: "2023", revenue: "1,200" }, { period: "2024", revenue: "1,400" }];
/** A checked surface as the server emits it: one bar chart drawn from a query's rows. */
export const activity: ActivityMessage = {
  id: "genui:revenue", role: "activity", activityType: "generative-ui-surface",
  content: { surfaceId: "revenue", target: "chat", catalogId: "knowledge-assistant/visual@1", status: "ready", rejected: [],
    operations: [{ version: "1.0", createSurface: { surfaceId: "revenue", catalogId: "knowledge-assistant/visual@1", dataModel: { q1: rows, q1_table: table }, components: [chart] } }] },
};
export function visualization(): Visualization {
  return { id: answerId, title: "Revenue", activities: [structuredClone(activity)], updated_at: date, read_only: false, sources: [1],
    citations: [{ n: 1, document_id: "document", filename: "Report.pdf", page_start: 1, page_end: 1, snippet: "Revenue 2023: 1200 USD; 2024: 1400 USD.", document_status: "indexed", unconfirmed: false }] };
}
export function answer(): Message {
  return { id: answerId, chatroom_id: roomId, role: "assistant", content: "Revenue increased between the reported periods. [1]", created_at: date, status: "completed", visualization_id: answerId, visualization_root_id: answerId, user_message_id: "question", citations: visualization().citations,
    parts: [{ type: "text", id: "text", text: "Revenue increased between the reported periods. [1]" }, { type: "activity", id: activity.id }], usage: { cost_usd: 0.02, input_tokens: 100, output_tokens: 100 }, reasoning_effort: "medium" };
}
