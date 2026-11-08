import { expect, test } from "@playwright/test";

import type { KnowledgeDocument, Message } from "../src/lib/types";
import { document as documentFixture, mockApi } from "./fixtures";

for (const width of [1024, 1138, 1280, 1440]) {
  test(`document columns stay aligned at ${width}px at default zoom`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    const indexed = new Date(Date.now() - 21 * 86400000).toISOString();
    const documents = [1, 18, 1000].map((page_count) => ({
      ...documentFixture, id: `document-${page_count}`, filename: `Policy ${page_count}.pdf`, page_count,
      processing: { ...documentFixture.processing, finished_at: indexed },
    }));
    await page.route("**/api/v1/documents?**", (route) => {
      const statuses = new URL(route.request().url()).searchParams.getAll("status");
      const items = !statuses.length || statuses.includes("indexed") ? documents : [];
      return route.fulfill({ json: { items, total: items.length, page: 1, page_size: 100 } });
    });
    await page.goto("/documents");
    const active = page.getByRole("region", { name: "Active", exact: true });
    const spaces = page.getByRole("region", { name: "Knowledge spaces", exact: true });
    await expect(active.getByRole("listitem")).toHaveCount(3);
    const list = (await active.boundingBox())!;
    const sidebar = (await spaces.boundingBox())!;
    expect(sidebar.x).toBeGreaterThan(list.x + list.width);
    const search = (await page.getByRole("textbox", { name: "Search documents by name", exact: true }).boundingBox())!;
    expect(sidebar.x + sidebar.width).toBeCloseTo(search.x + search.width, 0);
    const rows = active.getByRole("listitem");
    const offsets: number[] = [];
    const lengths: number[] = [];
    for (const row of await rows.all()) {
      const date = row.locator('dd[title="Indexed 3 weeks ago"]');
      expect((await date.boundingBox())!.height).toBeLessThanOrEqual(24);
      const actor = (await row.locator("dt").getByText("Uploaded by", { exact: true }).boundingBox())!;
      offsets.push(actor.x - (await row.boundingBox())!.x);
      lengths.push((await row.locator("dt").getByText("Length", { exact: true }).locator("..").locator("dd").boundingBox())!.x);
      await expect(row.getByText("Admin", { exact: true })).toBeVisible();
    }
    expect(Math.max(...offsets) - Math.min(...offsets)).toBeLessThan(1);
    expect(Math.max(...lengths) - Math.min(...lengths)).toBeLessThan(1);
    const bounds = await rows.evaluateAll((items) => items.map((item) => ({
      top: item.getBoundingClientRect().top, bottom: item.getBoundingClientRect().bottom,
      divider: getComputedStyle(item).borderBottomWidth,
    })));
    expect(bounds[0].divider).toBe("1px");
    expect(bounds[1].top).toBeCloseTo(bounds[0].bottom, 0);
    expect(bounds.every((item) => item.bottom - item.top <= 100)).toBe(true);
    const controls = await rows.first().evaluate((item) => {
      const state = item.querySelector('[data-slot="document-state"]')!.getBoundingClientRect();
      const actions = item.querySelector('[data-slot="document-actions"]')!.getBoundingClientRect();
      return actions.left - state.right;
    });
    expect(controls).toBeLessThanOrEqual(12);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}

const recorded: KnowledgeDocument = {
  ...documentFixture,
  usage: { cost_usd: 0.04, input_tokens: 16245, output_tokens: 15798 },
  status_history: Array.from({ length: 7 }, (_, i) => ({
    ...documentFixture.status_history[0], note: `History entry ${i + 1}`,
  })),
  processing: {
    ...documentFixture.processing, duration_ms: 62000,
    stages: [
      { name: "extract", attempt: 1, duration_ms: 90000, cost_usd: 1 },
      { name: "chunk", attempt: 2, duration_ms: 10, cost_usd: 0.0001 },
      { name: "extract", attempt: 2, duration_ms: 60000, cost_usd: 0.02 },
      { name: "merge", attempt: 2, duration_ms: 1900, cost_usd: 0.000001 },
      { name: "finalize", attempt: 2, duration_ms: 90, cost_usd: 0 },
    ].map((stage) => ({ ...stage, started_at: "2026-10-27T00:00:00Z", error: null })),
  },
};

for (const location of ["popup", "page"]) {
  test(`the ${location} uses one history toggle and labelled statistics`, async ({ page }) => {
    const state = await mockApi(page);
    state.document = recorded;
    if (location === "popup") {
      await page.goto("/documents");
      await page.getByRole("button", { name: "Policy.pdf", exact: true }).click();
    } else await page.goto("/document/document");
    const container = location === "popup" ? page.getByRole("dialog") : page.locator("main");
    const history = container.locator("details").filter({ has: page.locator("summary").getByText("History", { exact: true }) });
    await expect(history).not.toHaveAttribute("open", "");
    await history.locator("summary").click();
    await expect(history.getByRole("listitem")).toHaveCount(7);
    await expect(history.getByRole("button", { name: /Show all|Show less/ })).toHaveCount(0);
    await expect(history.locator("time").first()).toContainText("2026");
    await expect(history.locator("time").first()).toContainText("WIB");
    await expect(history.getByText("Changed by", { exact: false })).toHaveCount(7);
    await expect(history).not.toContainText("Latest change first");
    const layout = await history.getByRole("listitem").first().evaluate((element) => {
      const status = element.querySelector("div > span")!.getBoundingClientRect();
      const time = element.querySelector("time")!.getBoundingClientRect();
      return { columns: getComputedStyle(element).gridTemplateColumns.split(" ").length,
        statusTop: status.y, timeTop: time.y, overflow: element.scrollWidth > element.clientWidth + 1 };
    });
    expect(layout.overflow).toBe(false);
    if (layout.columns === 3) expect(Math.abs(layout.statusTop - layout.timeTop)).toBeLessThan(3);
    else expect(layout.timeTop).toBeGreaterThan(layout.statusTop);
    const usage = container.getByRole("region", { name: "LLM usage in total", exact: true });
    await expect(usage.locator("dt")).toHaveText(["Cost", "Input tokens", "Output tokens"]);
    await expect(usage.locator("dd")).toHaveText(["$0.04", "16,245", "15,798"]);
    const graph = container.getByRole("region", { name: "Knowledge graph", exact: true });
    await expect(graph.locator("dt")).toHaveText(["Entities", "Facts", "Joined entities", "Set aside by checks"]);
  });
}

test("indexing keeps complete totals in its summary without duplicating them in the breakdown", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  const state = await mockApi(page);
  state.document = recorded;
  await page.goto("/document/document");
  const details = page.locator("details").filter({ has: page.locator("summary").getByText("Indexing", { exact: true }) });
  await expect(details.locator("summary")).toContainText("1 min 02 s");
  await expect(details.locator("summary")).toContainText("$0.0201");
  await details.locator("summary").click();
  const rows = details.getByRole("listitem");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText("Extracting facts");
  await expect(rows.nth(1)).toContainText("<$0.0001");
  await expect(rows.nth(1)).toContainText("2 s");
  await expect(details).not.toContainText(/\d+\.\d+ s/);
  await expect(details.getByRole("group", { name: "Indexing total", exact: true })).toHaveCount(0);
  await expect(details.getByText("1 min 02 s", { exact: true })).toHaveCount(1);
  await expect(details.getByText("$0.0201", { exact: true })).toHaveCount(1);
  await expect(details).not.toContainText("Longer bars");
  for (const label of ["Stage", "Time", "Cost, USD"]) {
    await expect(details.getByText(label, { exact: true })).toHaveCount(0);
  }
  await expect(details.getByText("Splitting into passages", { exact: true })).toHaveCount(0);
  await expect(details.getByText("Finishing", { exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
});

test("a failed brief stage remains visible", async ({ page }) => {
  const state = await mockApi(page);
  state.document = {
    ...recorded, status: "failed", processing: { ...recorded.processing, stages: [
      { name: "finalize", attempt: 3, started_at: "2026-10-27T00:00:00Z", duration_ms: 120, error: "Saving failed" },
    ] },
  };
  await page.goto("/document/document");
  const details = page.locator("details").filter({ has: page.locator("summary").getByText("Indexing", { exact: true }) });
  await details.locator("summary").click();
  await expect(details.getByRole("listitem")).toContainText("Finishing · failed");
  await expect(details.getByRole("listitem")).toHaveAttribute("title", "Saving failed");
});

for (const width of [360, 1024, 1440]) {
  test(`document sidebar keeps actors aligned and dates readable at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const state = await mockApi(page);
    state.document = { ...recorded,
      uploaded_by: { ...recorded.uploaded_by, name: "Kevin Aditya Ikhsan" },
      status_history: (["indexed", "inactive", "pending_review"] as const).map((status) => ({
        ...recorded.status_history[0], status,
      })),
    };
    await page.goto("/document/document");
    const activity = page.getByRole("region", { name: "Document activity", exact: true });
    await expect(activity.locator("time")).toHaveCount(3);
    for (const time of await activity.locator("time").all()) {
      expect((await time.boundingBox())!.height).toBeLessThanOrEqual(20);
    }
    expect(await activity.evaluate((element) => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    const history = page.locator("details").filter({ has: page.locator("summary").getByText("History", { exact: true }) });
    await history.locator("summary").click();
    const actors = await history.getByText("Changed by", { exact: false }).evaluateAll((elements) =>
      elements.map((element) => element.parentElement!.getBoundingClientRect().x));
    expect(actors).toHaveLength(3);
    expect(Math.max(...actors) - Math.min(...actors)).toBeLessThan(1);
  });
}

async function mockConversation(page: Parameters<typeof mockApi>[0], overrides: Partial<Message> = {}): Promise<Message> {
  await mockApi(page);
  const date = "2026-10-27T00:00:00Z";
  const chatroom = {
    id: "room", title: "Policy review", space_ids: ["finance"], documents: [],
    usage: { cost_usd: 0.01, input_tokens: 1000, output_tokens: 200 },
    created_at: date, updated_at: date, last_message_at: date,
  };
  const answer: Message = {
    id: "answer", chatroom_id: "room", role: "assistant", content: "The policy requires approval.",
    status: "completed", created_at: date, citations: [], reasoning_effort: "medium",
    latency: { total_ms: 21500, first_token_ms: 1000 }, usage: chatroom.usage,
    suggestions: ["Who approves the request?"],
    ...overrides,
  };
  await page.route("**/api/v1/chatrooms", (route) => route.fulfill({ json: { items: [chatroom], max_chatrooms: 5 } }));
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => route.fulfill({ json: {
    items: [answer, { id: "question", chatroom_id: "room", role: "user", content: "What does the policy require?", created_at: date }], has_more: false,
  } }));
  return answer;
}

for (const width of [360, 1024]) {
  for (const metrics of [true, false]) {
    test(`an out-of-scope answer groups its message and footer at ${width}px with metrics ${metrics}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      const answer = await mockConversation(page, {
        ...(!metrics && { reasoning_effort: undefined, latency: undefined, usage: undefined }),
      });
      await page.goto("/chat/room");
      const toolbar = page.getByRole("group", { name: "Answer controls and details", exact: true });
      await expect(toolbar).toBeVisible();
      const normalFooterClass = await toolbar.getAttribute("class");
      const normalBodyClass = await toolbar.locator("..").getAttribute("class");
      answer.status = "refused";
      answer.content = "I can help with the policies in Finance, HR and Marketing. Please ask about those documents.";
      await page.reload();
      const status = toolbar.getByText("Outside the knowledge spaces", { exact: true });
      await expect(status).toBeVisible();
      await expect(toolbar.getByRole("group", { name: "Answer actions", exact: true })).toHaveCount(0);
      const card = toolbar.locator("..");
      await expect(card).toContainText("Please ask about those documents.");
      const geometry = await card.evaluate((element) => ({
        border: getComputedStyle(element).borderTopWidth,
        overflow: element.scrollWidth > element.clientWidth + 1,
        left: element.getBoundingClientRect().left,
      }));
      expect(geometry.border).toBe("0px");
      expect(await toolbar.getAttribute("class")).toBe(normalFooterClass);
      expect(await card.getAttribute("class")).toBe(normalBodyClass);
      expect(geometry.overflow).toBe(false);
      expect((await status.boundingBox())!.x - geometry.left).toBeLessThan(20);
      if (metrics) await expect(toolbar.getByLabel("Reasoning: medium", { exact: true })).toBeVisible();
    });
  }
}

for (const width of [360, 1024, 1440]) {
  test(`the compact answer toolbar retains all controls at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockConversation(page);
    await page.goto("/chat/room");
    const toolbar = page.getByRole("group", { name: "Answer controls and details", exact: true });
    await expect(toolbar).toBeVisible();
    for (const name of ["Copy the answer", "Think harder", "Helpful", "Not helpful", "Ask next"]) {
      await expect(toolbar.getByRole("button", { name, exact: true })).toBeVisible();
    }
    const metrics = toolbar.getByRole("group", { name: "Answer details", exact: true });
    await expect(metrics.getByLabel("Reasoning: medium", { exact: true })).toBeVisible();
    await expect(metrics).toContainText("21.5 s");
    await expect(metrics).toContainText("$0.01");
    await toolbar.getByRole("button", { name: "Not helpful", exact: true }).click();
    await expect(page.getByRole("heading", { name: "What was wrong with this answer?", exact: true })).toBeVisible();
    await page.keyboard.press("Escape");
    await toolbar.getByRole("button", { name: "Ask next", exact: true }).click();
    await expect(page.getByRole("button", { name: "Who approves the request?", exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}
