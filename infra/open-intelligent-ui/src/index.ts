import { serve } from "@hono/node-server";
import { WebStandardStreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/webStandardStreamableHttp.js";
import { McpServer, ResourceTemplate } from "@modelcontextprotocol/sdk/server/mcp.js";
import { Hono } from "hono";
import { bodyLimit } from "hono/body-limit";
import { listSkills, loadSkill } from "./upstream/skills.js";

function createMcpServer() {
  const server = new McpServer({ name: "document-generative-ui", version: "0.1.0" });
  server.registerResource("skills", new ResourceTemplate("skills://{name}", {
    list: async () => ({ resources: listSkills().map((name) => ({ name, uri: `skills://${name}`, mimeType: "text/plain" })) }),
  }), { description: "OpenIntelligentUI agent design skills", mimeType: "text/plain" }, async (uri, { name }) => ({
    contents: [{ uri: uri.href, mimeType: "text/plain", text: loadSkill(String(name)) }],
  }));
  server.registerTool("get_design_guidance", {
    description: "Read OpenIntelligentUI's playbook, advanced visualization and SVG diagram references.",
    inputSchema: {},
  }, async () => ({
    content: ["master-agent-playbook", "agent-skills-vol2", "svg-diagram-skill"].map((name) => ({
      type: "text" as const,
      text: `Design reference: ${name}\n${loadSkill(name)}`,
    })),
  }));
  return server;
}

const app = new Hono();
app.use("/mcp", bodyLimit({ maxSize: 1_000_000 }));
app.get("/health", (c) => c.json({ status: "ok" }));
// Stateless JSON-RPC over POST; there is no event stream to open with GET.
app.all("/mcp", async (c) => {
  if (c.req.method !== "POST") return c.text("Method not allowed", 405, { Allow: "POST" });
  if (c.req.header("origin")) return c.text("Browser connections are not supported", 403);
  if (Number(c.req.header("content-length") ?? 0) > 1_000_000) return c.text("Request too large", 413);
  const server = createMcpServer();
  const transport = new WebStandardStreamableHTTPServerTransport({
    sessionIdGenerator: undefined, enableJsonResponse: true,
  });
  await server.connect(transport);
  // A request that never completes, such as a batch that cancels its own call, ends here.
  let timer: NodeJS.Timeout | undefined;
  const timeout = new Promise<Response>((resolve) => {
    timer = setTimeout(() => resolve(c.text("The request took too long", 504)), 15_000);
  });
  try { return await Promise.race([transport.handleRequest(c.req.raw), timeout]); }
  finally { clearTimeout(timer); await transport.close(); await server.close(); }
});
serve({ fetch: app.fetch, port: 3100 });
