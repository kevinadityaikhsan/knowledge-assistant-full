import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { activity, answer, answerId, code, room, roomId, visualization } from "./native-fixtures";

test.afterEach(async ({ request }) => {
  await request.post("/api/copilotkit", { headers: { Authorization: "Bearer fixture" }, data: { method: "agent/stop", params: { agentId: "default", threadId: roomId } } });
});

test("native compaction progress precedes the answer without a separate saved turn", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", code, compacting: true } });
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
  await expect(page.frameLocator("iframe").locator("output")).toHaveText("1200 USD");
  await expect(page.getByText("Compacting conversation", { exact: false })).toHaveCount(0);
});

test("native runtime forwards tools and streams text plus UI before completion", async ({ page, request }) => {
  const tallCode = { ...code, css: `${code.css}main{min-height:1400px;align-content:start}` };
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", code: tallCode, gated: true, loadingGated: true } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  const visual = visualization();
  visual.activities[0].content.css = tallCode.css;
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
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => {
    if (route.request().method() === "PATCH") {
      const body = route.request().postDataJSON();
      visual.view.state[body.activity_id] = body.state; visual.revision++;
    }
    return route.fulfill({ json: route.request().method() === "PATCH" ? { id: visual.id, revision: visual.revision, view: visual.view, updated_at: visual.updated_at } : visual });
  });
  await page.goto("/chat");
  await page.getByRole("button", { name: "Visualize", exact: true }).click();
  await expect(page.getByRole("button", { name: "Visualize", exact: true })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("textbox", { name: "Your question" }).fill("Compare revenue");
  await expect(page.getByRole("button", { name: "Send question" })).toBeEnabled();
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Revenue increased between the reported periods.", { exact: false })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Comparing reported revenue", { exact: true })).toBeVisible();
  await expect(page.locator("iframe")).toHaveCount(0);
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.frameLocator("iframe").getByLabel("Period")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Comparing reported revenue", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Stop answer" })).toBeVisible();
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.frameLocator("iframe").locator("output")).toHaveText("1200 USD");
  await expect(page.getByRole("button", { name: "Send question" })).toBeVisible();
  await expect.poll(async () => page.getByRole("region", { name: "Conversation", exact: true }).locator(`#message-${answerId}`).evaluate((node) => node.getBoundingClientRect().top)).toBeGreaterThanOrEqual(96);
  const conversation = page.getByRole("region", { name: "Conversation", exact: true });
  const frame = await page.locator("iframe").boundingBox();
  await page.mouse.move(frame!.x + frame!.width / 2, frame!.y + 100);
  await page.mouse.wheel(0, 300);
  await expect.poll(() => conversation.evaluate((node) => node.scrollTop)).toBeGreaterThan(200);
  const readingAt = await conversation.evaluate((node) => node.scrollTop);
  await page.frameLocator("iframe").locator("main").evaluate((node) => { node.style.minHeight = "1800px"; });
  await expect.poll(async () => (await page.locator("iframe").boundingBox())!.height).toBeGreaterThanOrEqual(1800);
  await expect.poll(() => conversation.evaluate((node) => node.scrollTop)).toBeCloseTo(readingAt, 0);
  const status = await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json();
  expect(status.runs.length).toBe(2);
  expect(status.runs[0].tools.map((tool: { name: string }) => tool.name)).toContain("generateSandboxedUi");
  expect(status.runs[0].forwardedProps.visualization_requested).toBe(true);
  expect(status.runs[1].messages.at(-1).role).toBe("tool");
  await expect(page.getByRole("button", { name: "Visualize", exact: true })).toHaveAttribute("aria-pressed", "false");
  await page.frameLocator("iframe").getByLabel("Period").selectOption("2024");
  await expect.poll(() => visual.view.state[activity.id]?.period).toBe("2024");
  await page.reload();
  await expect(page.frameLocator("iframe").getByLabel("Period")).toHaveValue("2024");
});

test("stopping a native answer disconnects the remote generation", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", code, gated: true } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("textbox", { name: "Your question" }).fill("Visualize revenue");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.frameLocator("iframe").getByLabel("Period")).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "Stop answer" }).click();
  await expect.poll(async () => (await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json()).aborted).toBe(true);
  await expect(page.getByText("The answer was stopped.", { exact: true })).toBeVisible();
});

test("finishing a visual preserves a reader's earlier history position", async ({ page, request }) => {
  const tallCode = { ...code, css: `${code.css}main{min-height:1400px;align-content:start}` };
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", code: tallCode, gated: true } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  const visual = visualization(); visual.activities[0].content.css = tallCode.css;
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
  await expect(page.locator("iframe")).toHaveCount(1);
  const conversation = page.getByRole("region", { name: "Conversation", exact: true });
  await conversation.focus();
  await conversation.press("Home");
  await expect.poll(() => conversation.evaluate((node) => node.scrollTop)).toBe(0);
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.getByRole("button", { name: "Send question" })).toBeVisible();
  await expect(page.locator(`#message-${answerId}`)).toBeAttached();
  await expect.poll(() => conversation.evaluate((node) => node.scrollTop)).toBe(0);
});

test("runtime authenticates owner before run, stop or cached access", async ({ request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", code } });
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
