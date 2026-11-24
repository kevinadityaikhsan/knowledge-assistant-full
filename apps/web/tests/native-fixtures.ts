import type { ActivityMessage } from "@ag-ui/core";
import type { Message } from "../src/lib/types";
import type { Visualization } from "../src/lib/visualizations";

export const roomId = "111111111111111111111111";
export const answerId = "222222222222222222222222";
export const date = "2026-11-13T00:00:00Z";
export const room = { id: roomId, title: "Revenue explorer", section_id: null, space_ids: ["finance"], documents: [], created_at: date, updated_at: date, last_message_at: date, usage: { cost_usd: 0, input_tokens: 0, output_tokens: 0 } };
export const code = {
  initialHeight: 260, placeholderMessages: ["Comparing reported revenue"],
  css: "main{display:grid;gap:16px;padding:8px 0}label{display:flex;align-items:center;gap:8px}output{font-size:28px;font-weight:650}svg{display:block;width:100%;height:auto}select{padding:4px 8px;border:1px solid var(--color-border-tertiary);border-radius:6px}",
  html: '<head></head><body><main><label>Period <select><option>2023</option><option>2024</option></select></label><output aria-live="polite"></output><svg role="img" aria-label="Selected revenue" viewBox="0 0 600 70"><rect y="10" height="40" fill="#6471e5"/></svg><small>Reported revenue, USD [1]</small></main></body>',
  jsFunctions: "function draw(){const period=document.querySelector('select').value;const value=period==='2023'?1200:1400;document.querySelector('output').textContent=value+' USD';document.querySelector('rect').setAttribute('width',String(value/1400*580))}async function initialize(){const saved=await Websandbox.connection.remote.getViewState({});const select=document.querySelector('select');select.value=saved.period||'2023';select.onchange=async()=>{draw();await Websandbox.connection.remote.saveViewState({state:{period:select.value}})};draw()}",
  jsExpressions: ["initialize();"],
};
export const activity: ActivityMessage = { id: "call-native-activity", role: "activity", activityType: "open-generative-ui", content: { initialHeight: code.initialHeight, generating: false, css: code.css, cssComplete: true, html: [code.html], htmlComplete: true, jsFunctions: code.jsFunctions, jsFunctionsComplete: true, jsExpressions: code.jsExpressions, jsExpressionsComplete: true } };
export function visualization(): Visualization {
  return { id: answerId, title: "Revenue", activities: [structuredClone(activity)], view: { state: {} }, revision: 1, updated_at: date, read_only: false,
    citations: [{ n: 1, document_id: "document", filename: "Report.pdf", page_start: 1, page_end: 1, snippet: "Revenue 2023: 1200 USD; 2024: 1400 USD.", document_status: "indexed" }] };
}
export function answer(): Message {
  return { id: answerId, chatroom_id: roomId, role: "assistant", content: "Revenue increased between the reported periods. [1]", created_at: date, status: "completed", visualization_id: answerId, visualization_root_id: answerId, user_message_id: "question", citations: visualization().citations,
    parts: [{ type: "text", id: "text", text: "Revenue increased between the reported periods. [1]" }, { type: "activity", id: activity.id }], usage: { cost_usd: 0.02, input_tokens: 100, output_tokens: 100 }, reasoning_effort: "medium" };
}
