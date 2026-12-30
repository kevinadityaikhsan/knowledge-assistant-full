import { expect, test } from "@playwright/test";
import { readFile, writeFile } from "node:fs/promises";
import { mockApi, mockRooms } from "./fixtures";
import { activity, answer, answerId, room, roomId, visualization } from "./native-fixtures";

test.afterEach(async ({ request }) => {
  await request.post("/api/copilotkit", { headers: { Authorization: "Bearer fixture" }, data: { method: "agent/stop", params: { agentId: "default", threadId: roomId } } });
});

// The server's first chat request loads CopilotKit's runtime, which takes seconds.
test.beforeAll(({ request }) => request.post("/api/copilotkit"));

// The history can still be read again when a test's last check passes.
test.afterEach(({ page }) => page.unrouteAll({ behavior: "ignoreErrors" }));

test("native compaction progress precedes the answer without a separate saved turn", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", activity, compacting: true } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, async (route) => {
    const status = await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json();
    return route.fulfill({ json: { items: status.finished ? [answer()] : [], has_more: false } });
  });
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visualization() }));
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("textbox", { name: "Your question" }).fill("Compare revenue");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Compacting conversation" })).toContainText("Your saved history stays available.");
  await expect(page.getByText("Revenue increased between the reported periods.", { exact: false })).toHaveCount(0);
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.getByText("Revenue by year", { exact: true })).toBeVisible();
  await expect(page.getByText("Compacting conversation", { exact: false })).toHaveCount(0);
});

test("the runtime offers CopilotKit's catalog and shows the visual between the answer and its details", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", activity, gated: true } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  await mockRooms(page, [room]);
  let created = false;
  await page.route(/\/api\/v1\/chatrooms(?:\?.*)?$/, (route) => {
    if (route.request().method() === "POST") { created = true; return route.fulfill({ status: 201, json: room }); }
    return route.fulfill({ json: { items: created ? [room] : [], has_more: false } });
  });
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, async (route) => {
    const status = await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json();
    return route.fulfill({ json: { items: status.finished ? [answer(), { id: "question", chatroom_id: roomId, role: "user", content: "Compare revenue", created_at: answer().created_at }] : [], has_more: false } });
  });
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visualization() }));
  await page.goto("/chat");
  await page.getByRole("button", { name: "Visualize", exact: true }).click();
  await page.getByRole("textbox", { name: "Your question" }).fill("Compare revenue");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Revenue increased between the reported periods.", { exact: false })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Revenue by year", { exact: true })).toHaveCount(0);
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  const title = page.getByText("Revenue by year", { exact: true });
  await expect(title).toBeVisible({ timeout: 15_000 });
  const details = page.getByText("Both figures are in USD.", { exact: true });
  await expect(details).toBeVisible();
  // The answer's sentence, then the visual, then its details.
  const top = async (locator: typeof title) => (await locator.boundingBox())!.y;
  expect(await top(page.getByText("Revenue increased between the reported periods.", { exact: false }).first())).toBeLessThan(await top(title));
  expect(await top(title)).toBeLessThan(await top(details));
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.getByRole("button", { name: "Send question" })).toBeVisible();
  const status = await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json();
  expect(status.runs.length).toBe(1);
  const [run] = status.runs;
  expect(run.tools.map((tool: { name: string }) => tool.name)).toEqual(["render_ui"]);
  expect(run.context.some((entry: { description: string }) => entry.description.startsWith("Generative UI guide"))).toBe(true);
  const catalog = run.forwardedProps.copilotkit.ui["1.0"].inlineCatalogs[0];
  const offer = { guide: run.context.find((entry: { description: string }) => entry.description.startsWith("Generative UI guide")).value, tool_parameters: run.tools[0].parameters };
  // The API's surface checks and the visual agent's evaluation read these files, which UPDATE_CATALOG=1 rewrites after a CopilotKit change.
  if (process.env.UPDATE_CATALOG) {
    await writeFile("tests/visual-catalog.json", JSON.stringify(catalog, null, 1) + "\n");
    await writeFile("tests/visual-offer.json", JSON.stringify(offer, null, 1) + "\n");
  }
  expect(catalog).toEqual(JSON.parse(await readFile("tests/visual-catalog.json", "utf8")));
  expect(offer).toEqual(JSON.parse(await readFile("tests/visual-offer.json", "utf8")));
  expect(Object.keys(catalog.components)).not.toContain("HtmlView");
  expect(run.forwardedProps.visualization_requested).toBe(true);
  await expect(page.getByRole("button", { name: "Visualize", exact: true })).toHaveAttribute("aria-pressed", "false");
});

test("an answer still at work after its first sentences says so under them until it goes on", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", gated: true, status: { step: "visualizing" } } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("textbox", { name: "Your question" }).fill("How did revenue change?");
  await page.getByRole("button", { name: "Send question" }).click();
  const point = page.getByText("Revenue increased between the reported periods.", { exact: false });
  const working = page.getByRole("status").filter({ hasText: "Preparing the visual" });
  await expect(point).toBeVisible({ timeout: 15_000 });
  await expect(working).toBeVisible();
  const [above, below] = [await point.boundingBox(), await working.boundingBox()];
  expect(below!.y).toBeGreaterThanOrEqual(above!.y + above!.height);
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.getByText("Both figures are in USD.", { exact: true })).toBeVisible();
  await expect(point).toBeVisible();
  await expect(working).toHaveCount(0);
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
});

const reading = [
  { n: 1, document_id: "aaaaaaaaaaaaaaaaaaaaaaaa", filename: "Behaviour in schools - February 2024.pdf", page_start: 25, page_end: 25, snippet: "Suspension and permanent exclusion", document_status: "indexed", unconfirmed: false },
  { n: 2, document_id: "bbbbbbbbbbbbbbbbbbbbbbbb", filename: "Pupil absence tables.xlsx", page_start: 2, page_end: 2, snippet: "Table 1", document_status: "indexed", unconfirmed: false, worksheet: "Table 1", cell_range: "A1:C9" },
];

for (const width of [1440, 390]) {
  test(`the pages an answer is written from open while the reader waits at ${width}px`, async ({ page, request }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", reading } });
    await mockApi(page);
    await page.unroute("**/api/copilotkit");
    await mockRooms(page, [room]);
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
    await page.goto(`/chat/${roomId}`);
    await page.getByRole("textbox", { name: "Your question" }).fill("How should a school decide on an exclusion?");
    await page.getByRole("button", { name: "Send question" }).click();
    const pages = page.getByRole("group", { name: "Reading" });
    await expect(pages.getByRole("button")).toHaveCount(2, { timeout: 15_000 });
    await expect(page.getByRole("status").filter({ hasText: "Thinking it through" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    await page.screenshot({ path: info.outputPath("reading.png") });
    await pages.getByRole("button", { name: "Pupil absence tables.xlsx, Table 1" }).click();
    await expect(page.getByRole("button", { name: "Copy 'Table 1'!A1:C9" })).toBeVisible();
    await expect(page.getByText("[2]", { exact: true })).toHaveCount(0);
    await page.keyboard.press("Escape");
    await pages.getByRole("button", { name: "Behaviour in schools - February 2024.pdf, p. 25" }).click();
    const opened = width > 900 ? page.getByRole("complementary", { name: /^Source: Behaviour in schools/ }) : page.getByRole("dialog", { name: /Behaviour in schools/ });
    await expect(opened).toBeVisible();
    await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
    await expect(page.getByText("Both figures are in USD.", { exact: true })).toBeAttached();
    await expect(pages).toHaveCount(0);
    await expect(opened).toBeVisible();
    await page.screenshot({ path: info.outputPath("opened.png") });
    await page.keyboard.press("Escape");
    await expect(opened).toHaveCount(0);
    if (width > 900) await expect(page.getByRole("textbox", { name: "Your question" })).toBeFocused();
  });
}

test("an answer that fails keeps the pages it had found", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", reading, fails: true } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("textbox", { name: "Your question" }).fill("How should a school decide on an exclusion?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByRole("group", { name: "Reading" })).toBeVisible({ timeout: 15_000 });
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.getByRole("alert").filter({ hasText: "The answer failed" })).toBeVisible();
  await expect(page.getByRole("group", { name: "Pages found" }).getByRole("button")).toHaveCount(2);
});

test("stopping a native answer disconnects the remote generation", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", activity, gated: true } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("textbox", { name: "Your question" }).fill("Visualize revenue");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Revenue increased between the reported periods.", { exact: false })).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "Stop answer" }).click();
  await expect.poll(async () => (await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json()).aborted).toBe(true);
  await expect(page.getByText("The answer was stopped.", { exact: true })).toBeVisible();
});

test("finishing a visual preserves a reader's earlier history position", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", activity, gated: true } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  const visual = visualization();
  const earlier = { ...answer(), id: "444444444444444444444444", visualization_id: null, parts: [], content: Array.from({ length: 40 }, (_, index) => `Earlier context ${index}.`).join("\n\n") };
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, async (route) => {
    const status = await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json();
    return route.fulfill({ json: { items: status.finished ? [answer(), earlier] : [earlier], has_more: false } });
  });
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("textbox", { name: "Your question" }).fill("Compare revenue");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Revenue increased between the reported periods.", { exact: false })).toBeVisible({ timeout: 15_000 });
  const conversation = page.getByRole("region", { name: "Conversation", exact: true });
  await conversation.focus();
  await conversation.press("Home");
  await expect.poll(() => conversation.evaluate((node) => node.scrollTop)).toBe(0);
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.getByText("Both figures are in USD.", { exact: true })).toBeAttached();
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.getByRole("button", { name: "Send question" })).toBeVisible();
  await expect(page.locator(`#message-${answerId}`)).toBeAttached();
  await expect.poll(() => conversation.evaluate((node) => node.scrollTop)).toBe(0);
});

test("runtime authenticates owner before run, stop or cached access", async ({ request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", activity } });
  const body = { threadId: roomId, runId: crypto.randomUUID(), messages: [{ id: "u", role: "user", content: "Visualize revenue" }], tools: [], context: [], state: {} };
  const anonymous = await request.post("/api/copilotkit", { data: { method: "info" } });
  expect(anonymous.status()).toBe(401);
  for (const method of ["agent/run", "agent/stop"]) {
    const response = await request.post("/api/copilotkit", { headers: { Authorization: "Bearer other" }, data: { method, params: { agentId: "default", threadId: roomId }, body } });
    expect(response.status()).toBe(404);
  }
  for (const method of ["agent/connect", "resource/request"]) {
    const response = await request.post("/api/copilotkit", { headers: { Authorization: "Bearer fixture" }, data: { method, params: { agentId: "default", threadId: roomId }, body } });
    expect(response.status()).toBe(404);
  }
});
