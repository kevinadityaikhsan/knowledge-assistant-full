import { HttpAgent } from "@ag-ui/client";
import { CopilotRuntime, InMemoryAgentRunner, createCopilotRuntimeHandler } from "@copilotkit/runtime/v2";

const apiOrigin = process.env.API_ORIGIN ?? "http://localhost:8000";
const runner = new InMemoryAgentRunner({ maxRunsPerThread: 1 });

// The codes the API uses for the same statuses.
const CODES: Record<number, string> = { 401: "UNAUTHORIZED", 404: "NOT_FOUND", 422: "VALIDATION_ERROR", 503: "UNAVAILABLE" };

function problem(status: number, message: string) {
  return Response.json({ error: { code: CODES[status] ?? "BAD_REQUEST", message, details: {} } }, { status });
}

async function readBody(request: Request): Promise<string | null> {
  const reader = request.body?.getReader();
  if (!reader) return "";
  const decoder = new TextDecoder();
  let size = 0, text = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) return text + decoder.decode();
    size += value.byteLength;
    if (size > 350_000) { void reader.cancel(); return null; }
    text += decoder.decode(value, { stream: true });
  }
}

export async function POST(request: Request) {
  const authorization = request.headers.get("authorization");
  if (!authorization?.startsWith("Bearer ")) return problem(401, "Sign in to continue.");
  const headers = { Authorization: authorization };
  const identity = await fetch(`${apiOrigin}/api/v1/me`, { headers, cache: "no-store", signal: request.signal }).catch(() => problem(503, "The chat service is temporarily unavailable."));
  if (!identity.ok) return new Response(identity.body, { status: identity.status, headers: identity.headers });
  const { user } = await identity.json();
  let envelope;
  let raw;
  try {
    raw = await readBody(request);
    if (raw === null) return problem(413, "The chat request is too large.");
    envelope = JSON.parse(raw);
  } catch {
    return problem(400, "Send a valid chat request.");
  }
  if (!envelope || typeof envelope !== "object" || Array.isArray(envelope)) return problem(400, "Send a chat request object.");
  if (!["info", "agent/run", "agent/stop"].includes(envelope.method)) return problem(404, "The operation is unavailable.");
  if (envelope.method !== "info") {
    const thread = envelope.method === "agent/run" ? envelope.body?.threadId : envelope.params?.threadId;
    if (typeof thread !== "string" || !/^[0-9a-f]{24}$/.test(thread)) return problem(422, "The chatroom is invalid.");
    const owned = await fetch(`${apiOrigin}/api/v1/chatrooms/${thread}`, { headers, cache: "no-store", signal: request.signal }).catch(() => problem(503, "The chat service is temporarily unavailable."));
    if (!owned.ok) return new Response(owned.body, { status: owned.status, headers: owned.headers });
    await owned.body?.cancel();
  }
  const copilot = new CopilotRuntime({
    agents: { default: new HttpAgent({ url: `${apiOrigin}/api/v1/agent/run`, headers }) },
    identifyUser: () => ({ id: user.id, name: user.name }),
    runner,
    openGenerativeUI: true,
    generativeUI: false,
  });
  const forwarded = new Headers(request.headers);
  forwarded.delete("content-length");
  return createCopilotRuntimeHandler({ runtime: copilot, basePath: "/api/copilotkit", mode: "single-route" })(new Request(request.url, { method: "POST", headers: forwarded, body: raw, signal: request.signal }));
}
