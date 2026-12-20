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
  event({ type: "CUSTOM", name: "accepted", value: { user_message_id: "question" } });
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
  if (item.reading) {
    event({ type: "CUSTOM", name: "reading", value: { citations: item.reading } });
    event({ type: "CUSTOM", name: "status", value: { step: "writing", effort: "medium" } });
    await new Promise((resolve) => { item.release = resolve; });
    if (item.fails) { item.finished = true; event({ type: "RUN_ERROR", message: "The answer failed. Try again.", code: "UPSTREAM_ERROR" }); return response.end(); }
  }
  const text = (id, delta) => {
    event({ type: "TEXT_MESSAGE_START", messageId: id, role: "assistant" });
    event({ type: "TEXT_MESSAGE_CONTENT", messageId: id, delta });
    event({ type: "TEXT_MESSAGE_END", messageId: id });
  };
  text("text", "Revenue increased between the reported periods. [1]");
  if (item.status) event({ type: "CUSTOM", name: "status", value: item.status });
  // The visual arrives where the answer reached when it was drawn, then the details follow.
  const visual = () => {
    if (item.activity) event({ type: "ACTIVITY_SNAPSHOT", messageId: item.activity.id, activityType: item.activity.activityType, content: item.activity.content });
    text("after", "Both figures are in USD.");
    // A gated answer also waits to end, so a test can read the streamed order first.
    if (item.gated) item.release = finish;
    else finish();
  };
  if (item.gated) item.release = visual;
  else visual();
}).listen(3180, "127.0.0.1");
