import { createServer } from "node:http";

const fixtures = new Map();
const send = (response, value, status = 200) => { response.writeHead(status, { "content-type": "application/json" }); response.end(JSON.stringify(value)); };
const read = async (request) => { let body = ""; for await (const chunk of request) body += chunk; return body ? JSON.parse(body) : {}; };
createServer(async (request, response) => {
  const path = new URL(request.url, "http://localhost").pathname;
  if (path === "/health") return send(response, { ok: true });
  if (path === "/fixture" && request.method === "POST") {
    const body = await read(request);
    fixtures.set(body.threadId, { ...body, runs: [], finished: false });
    return send(response, { ok: true });
  }
  if (path.startsWith("/fixture/")) {
    const item = fixtures.get(path.split("/").at(-1));
    if (request.method === "POST") item?.release?.();
    return send(response, item ? { runs: item.runs, finished: item.finished, aborted: !!item.aborted } : {});
  }
  const token = request.headers.authorization;
  if (!["Bearer fixture", "Bearer other"].includes(token)) return send(response, { error: { code: "UNAUTHORIZED", message: "Sign in." } }, 401);
  const owner = token === "Bearer fixture" ? "admin" : "other";
  if (path === "/api/v1/me") return send(response, { user: { id: owner, name: owner } });
  if (path.startsWith("/api/v1/chatrooms/")) {
    const item = fixtures.get(path.split("/")[4]);
    return send(response, item?.owner === owner ? { items: [] } : { error: { code: "NOT_FOUND", message: "Not found." } }, item?.owner === owner ? 200 : 404);
  }
  if (path !== "/api/v1/agent/run") return send(response, {}, 404);
  const input = await read(request);
  const item = fixtures.get(input.threadId);
  if (item?.owner !== owner) return send(response, {}, 404);
  item.runs.push(input);
  response.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  response.on("close", () => { if (!item.finished) item.aborted = true; });
  const event = (value) => response.write(`data: ${JSON.stringify(value)}\n\n`);
  event({ type: "RUN_STARTED", threadId: input.threadId, runId: input.runId });
  const finish = () => {
    item.finished = true;
    event({ type: "CUSTOM", name: "done", value: { message_id: "222222222222222222222222", status: "completed" } });
    event({ type: "RUN_FINISHED", threadId: input.threadId, runId: input.runId });
    response.end();
  };
  if (input.messages.at(-1)?.role === "tool") return finish();
  event({ type: "CUSTOM", name: "accepted", value: { user_message_id: "question" } });
  if (item.figure) {
    const text = (id, delta) => {
      event({ type: "TEXT_MESSAGE_START", messageId: id, role: "assistant" });
      event({ type: "TEXT_MESSAGE_CONTENT", messageId: id, delta });
      event({ type: "TEXT_MESSAGE_END", messageId: id });
    };
    const snapshot = (content) => event({ type: "ACTIVITY_SNAPSHOT", messageId: "fig-activity", activityType: "knowledge-figure", content });
    if (!item.figureOnly) text("before", "Special schools have the highest absence rate.");
    snapshot({ kind: "bar", status: "pending" });
    if (!item.figureOnly) text("after", "Primary schools have the lowest rate. [2]");
    if (item.citations) event({ type: "CUSTOM", name: "citations", value: { citations: item.citations } });
    const ready = () => { snapshot(item.figure); finish(); };
    if (item.gated) item.release = ready;
    else ready();
    return;
  }
  if (item.chunks) {
    // Text arriving in timed pieces, as a model streams it.
    event({ type: "TEXT_MESSAGE_START", messageId: "text", role: "assistant" });
    for (const delta of item.chunks) {
      event({ type: "TEXT_MESSAGE_CONTENT", messageId: "text", delta });
      await new Promise((resolve) => setTimeout(resolve, item.delay ?? 40));
    }
    event({ type: "TEXT_MESSAGE_END", messageId: "text" });
    return finish();
  }
  if (item.compacting) {
    event({ type: "CUSTOM", name: "status", value: { step: "compacting", estimated_tokens: 16042, threshold: 16000 } });
    await new Promise((resolve) => { item.release = resolve; });
    event({ type: "CUSTOM", name: "status", value: { step: "writing", effort: "medium" } });
  }
  event({ type: "TEXT_MESSAGE_START", messageId: "text", role: "assistant" });
  event({ type: "TEXT_MESSAGE_CONTENT", messageId: "text", delta: "Revenue increased between the reported periods. [1]" });
  event({ type: "TEXT_MESSAGE_END", messageId: "text" });
  event({ type: "TOOL_CALL_START", toolCallId: "call-native", toolCallName: "generateSandboxedUi", parentMessageId: "tool-message" });
  const code = JSON.stringify(item.code);
  const boundary = Math.max(1, code.indexOf("</body>"));
  const complete = () => {
    event({ type: "TOOL_CALL_ARGS", toolCallId: "call-native", delta: code.slice(boundary) });
    event({ type: "TOOL_CALL_END", toolCallId: "call-native" });
    finish();
  };
  const preview = () => {
    const start = item.loadingGated ? code.indexOf(',"css":') : 0;
    event({ type: "TOOL_CALL_ARGS", toolCallId: "call-native", delta: code.slice(start, boundary) });
    if (item.gated) item.release = complete;
    else complete();
  };
  if (item.loadingGated) {
    event({ type: "TOOL_CALL_ARGS", toolCallId: "call-native", delta: code.slice(0, code.indexOf(',"css":')) });
    item.release = preview;
  } else preview();
}).listen(3180, "127.0.0.1");
