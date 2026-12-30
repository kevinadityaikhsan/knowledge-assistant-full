import { expect, test } from "@playwright/test";

import type { KnowledgeDocument, Message } from "../src/lib/types";
import { document as documentFixture, mockApi, mockRooms } from "./fixtures";

const recorded: KnowledgeDocument = {
  ...documentFixture,
  usage: { cost_usd: 0.04, input_tokens: 16245, output_tokens: 15798 },
  status_history: Array.from({ length: 7 }, (_, i) => ({
    ...documentFixture.status_history[0], note: `History entry ${i + 1}`,
  })),
  processing: {
    ...documentFixture.processing, duration_ms: 62000,
    stages: [
      { name: "extract", refused: [], attempt: 1, duration_ms: 90000, cost_usd: 1 },
      { name: "chunk", refused: [], attempt: 2, duration_ms: 10, cost_usd: 0.0001 },
      { name: "extract", refused: [], attempt: 2, duration_ms: 60000, cost_usd: 0.02 },
      { name: "merge", refused: [], attempt: 2, duration_ms: 1900, cost_usd: 0.000001 },
      { name: "finalize", refused: [], attempt: 2, duration_ms: 90, cost_usd: 0 },
    ].map((stage) => ({ ...stage, started_at: "2026-10-27T00:00:00Z", error: null })),
  },
};

for (const location of ["popup", "page"]) {
  test(`the ${location} says why indexing failed and whether indexing waits for an admin`, async ({ page }) => {
    const reason = "The model service failed to answer.";
    const stopped = `${reason} Indexing is stopped until this document is retried or removed.`;
    const tried = [{ name: "conflicts", refused: [], attempt: 1, started_at: "2026-10-27T00:00:00Z", duration_ms: 9, error: reason }];
    const { processing } = documentFixture;
    const cases: [Partial<KnowledgeDocument>, string | null][] = [
      [{ status: "failed", processing: { ...processing, error: reason } }, reason],
      [{ status: "failed", processing: { ...processing, error: stopped } }, stopped],
      // A published document's every step succeeded, so a try that failed before tells its reader nothing.
      [{ processing: { ...processing, stages: tried } }, null],
    ];
    const state = await mockApi(page);
    for (const [overrides, told] of cases) {
      state.document = { ...documentFixture, ...overrides };
      if (location === "popup") {
        await page.goto("/documents/all");
        await page.getByRole("button", { name: "Policy.pdf", exact: true }).click();
      } else await page.goto("/document/document");
      const container = location === "popup" ? page.getByRole("dialog") : page.locator("main");
      await expect(container.getByText("Document activity")).toBeVisible();
      if (told) await expect(container.getByText(told, { exact: true })).toBeVisible();
      // The note stands with its alert sign, apart from the activity list that keeps each try's error.
      const note = container.locator("p").filter({ has: page.locator("svg") }).filter({ hasText: /failed|stopped/ });
      await expect(note).toHaveCount(told ? 1 : 0);
    }
  });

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
    const usage = container.getByRole("region", { name: "Cost to prepare", exact: true });
    await expect(usage.locator("dt")).toHaveText(["Reading and indexing"]);
    await expect(usage.locator("dd")).toHaveText(["$0.04"]);
    const graph = container.getByRole("region", { name: "Knowledge graph", exact: true });
    await expect(graph.locator("dt")).toHaveText(["Facts", "People, forms and topics", "Of these, also in other documents"]);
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

test("a failed brief stage remains visible with its reason", async ({ page }) => {
  const state = await mockApi(page);
  state.document = {
    ...recorded, status: "failed", processing: { ...recorded.processing, stages: [
      { name: "finalize", refused: [], attempt: 3, started_at: "2026-10-27T00:00:00Z", duration_ms: 120, error: "Saving failed." },
    ] },
  };
  await page.goto("/document/document");
  const details = page.locator("details").filter({ has: page.locator("summary").getByText("Indexing", { exact: true }) });
  await details.locator("summary").click();
  await expect(details.getByRole("listitem")).toContainText("FinishingFailed");
  await expect(details.getByText("Saving failed.", { exact: true })).toBeVisible();
});

test("an answer a step refused before one passed is shown under the step", async ({ page }) => {
  const state = await mockApi(page);
  const read = { name: "ocr", attempt: 1, started_at: "2026-10-28T00:00:00Z", duration_ms: 3000, cost_usd: 0.01, error: null,
    refused: ["Page 3: The table's cells do not make one grid of rows and columns."] };
  state.document = { ...recorded, processing: { ...recorded.processing, stages: [read] } };
  await page.goto("/document/document");
  const details = page.locator("details").filter({ has: page.locator("summary").getByText("Indexing", { exact: true }) });
  await details.locator("summary").click();
  await expect(details.getByText("Asked again: Page 3: The table's cells do not make one grid of rows and columns.")).toBeVisible();
  await expect(details.getByText("Failed", { exact: true })).toHaveCount(0);
});

test("a step tried again later is one row with how its last try went and what all of them cost", async ({ page }) => {
  const state = await mockApi(page);
  const tried = (cost_usd: number, error: string | null) => (
    { name: "suggest", refused: [], attempt: 2, started_at: "2026-10-28T00:00:00Z", duration_ms: 3000, cost_usd, error });
  for (const [last, failed] of [[tried(0.02, "The model service failed to answer."), 1], [tried(0.02, null), 0]] as const) {
    state.document = { ...recorded, processing: { ...recorded.processing,
      stages: [...recorded.processing.stages, tried(0.01, "The LLM budget is used up."), tried(0.01, "The LLM budget is used up."), last] } };
    await page.goto("/document/document");
    const details = page.locator("details").filter({ has: page.locator("summary").getByText("Indexing", { exact: true }) });
    await details.locator("summary").click();
    const step = details.getByRole("listitem").filter({ hasText: "Writing its questions" });
    await expect(step).toHaveCount(1);
    await expect(step).toContainText("$0.0400");
    await expect(step.getByText("Failed", { exact: true })).toHaveCount(failed);
    await expect(details.getByText("The LLM budget is used up.")).toHaveCount(0);
  }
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
    id: "room", title: "Policy review", section_id: null, space_ids: ["finance"], documents: [],
    usage: { cost_usd: 0.01, input_tokens: 1000, output_tokens: 200 },
    created_at: date, updated_at: date, last_message_at: date,
  };
  const answer: Message = {
    id: "answer", chatroom_id: "room", role: "assistant", content: "The policy requires approval.",
    status: "completed", created_at: date, citations: [], reasoning_effort: "medium",
    latency: { total_ms: 21500, first_token_ms: 1000 }, usage: chatroom.usage,
    suggestions: ["Who approves the request?"],
    topics: [{ id: "approval", space_id: "finance", name: "Approval request", type: "activity" }],
    ...overrides,
  };
  await mockRooms(page, [chatroom]);
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => route.fulfill({ json: {
    items: [answer, { id: "question", chatroom_id: "room", role: "user", content: "What does the policy require?", created_at: date }], has_more: false,
  } }));
  return answer;
}

for (const width of [360, 1024]) {
  test(`a reply to small talk stands on its own at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockConversation(page, { status: "refused", content: "Happy to help.", suggestions: [] });
    await page.goto("/chat/room");
    const answer = page.locator("#message-answer");
    await expect(answer).toHaveText("Happy to help.");
    await expect(answer.getByRole("group", { name: "Answer actions", exact: true })).toHaveCount(0);
    expect(await answer.evaluate((element) => element.scrollWidth > element.clientWidth + 1)).toBe(false);
  });
}

for (const width of [360, 1024, 1440]) {
  test(`an answer keeps its details one press away and offers the next questions at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockConversation(page);
    await page.goto("/chat/room");
    const actions = page.getByRole("group", { name: "Answer actions", exact: true });
    for (const name of ["Copy the answer", "Helpful", "Not helpful", "Answer again", "More about this answer"]) {
      await expect(actions.getByRole("button", { name, exact: true })).toBeVisible();
    }
    await expect(page.getByText("21.5 s", { exact: true })).toHaveCount(0);
    await actions.getByRole("button", { name: "More about this answer", exact: true }).click();
    for (const value of ["21.5 s", "medium", "$0.01"]) await expect(page.getByText(value, { exact: true })).toBeVisible();
    await page.keyboard.press("Escape");
    await actions.getByRole("button", { name: "Not helpful", exact: true }).click();
    await expect(page.getByRole("heading", { name: "What was wrong with this answer?", exact: true })).toBeVisible();
    await page.keyboard.press("Escape");
    const next = page.getByRole("button", { name: "Who approves the request?", exact: true });
    await expect(next).toHaveCount(0);
    await actions.getByRole("button", { name: "Ask next", exact: true }).hover();
    await expect(next).toBeVisible();
    await page.keyboard.press("Escape");
    // The topics are the entities the server read from the cited passages, never words matched in the answer.
    await expect(page.locator("#message-answer").getByRole("link")).toHaveCount(0);
    await actions.getByRole("button", { name: "Explore", exact: true }).click();
    const topic = page.getByRole("link", { name: /Approval request/ });
    await expect(topic).toHaveAttribute("href", /entity=approval/);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}
