import { expect, test, type Page } from "@playwright/test";

import { aguiStream, mockApi, mockRooms } from "./fixtures";
import { room, roomId, visualization } from "./native-fixtures";
import type { Message } from "../src/lib/types";

function gate() {
  let release!: () => void;
  const promise = new Promise<void>(resolve => { release = resolve; });
  return { promise, release };
}

async function conversation(page: Page, count: number, visual = false) {
  await mockApi(page);
  await mockRooms(page, [room]);
  const records: Message[] = Array.from({ length: count }, (_, index) => ({
    id: (index + 1).toString(16).padStart(24, "0"), chatroom_id: roomId,
    role: index % 2 ? "assistant" : "user", content: `${index % 2 ? "Answer" : "Question"} ${index}`,
    created_at: new Date(Date.UTC(2026, 10, 1, 0, 0, index)).toISOString(), status: "completed", citations: [],
  }));
  for (const [index, message] of records.entries()) {
    if (!visual || index % 20 !== 19) continue;
    message.visualization_id = message.id;
    message.visualization_root_id = message.id;
    message.parts = [{ type: "text", id: `text-${index}`, text: message.content }, { type: "activity", id: `view-${index}` }];
    message.citations = visualization().citations;
    await page.route(`**/api/v1/messages/${message.id}/visualization`, route => {
      const view = visualization();
      view.id = message.id;
      view.activities[0].id = `view-${index}`;
      return route.fulfill({ json: view });
    });
  }
  const state: { records: Message[]; reads: (string | null)[]; beforeRead: (before: string | null) => Promise<void> } = { records, reads: [], beforeRead: async () => {} };
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, async route => {
    const params = new URL(route.request().url()).searchParams;
    const before = params.get("before");
    state.reads.push(before);
    const ordered = [...state.records].reverse();
    const start = before ? ordered.findIndex(message => message.id === before) + 1 : 0;
    const limit = Number(params.get("limit"));
    const snapshot = structuredClone({ items: ordered.slice(start, start + limit), has_more: start + limit < ordered.length });
    await state.beforeRead(before);
    await route.fulfill({ json: snapshot }).catch(() => {});
  });
  return state;
}

async function loadAll(page: Page) {
  const earlier = page.getByRole("button", { name: "Load earlier messages", exact: true });
  while (await earlier.count()) {
    const count = await page.locator("[data-answer]").count();
    await earlier.click();
    await expect.poll(() => page.locator("[data-answer]").count()).toBeGreaterThan(count);
    await expect(page.getByRole("button", { name: "Loading…", exact: true })).toHaveCount(0);
  }
}

for (const count of [50, 150, 300]) {
  test(`${count} messages retain history and use one completion read`, async ({ page }, testInfo) => {
    test.setTimeout(60_000);
    const state = await conversation(page, count, true);
    await page.addInitScript(() => {
      const original = String.prototype.replace;
      const counters = window as unknown as { historyParses: number };
      counters.historyParses = 0;
      Object.defineProperty(String.prototype, "replace", { value: function (this: string, search: unknown, ...args: unknown[]) {
        if (search instanceof RegExp && search.source === "\\[(\\d+)\\]" && /^Answer \d+$/.test(String(this))) counters.historyParses++;
        return Reflect.apply(original, this, [search, ...args]);
      } });
    });
    await page.route("**/api/copilotkit", async route => {
      if (route.request().postDataJSON()?.method === "info") return route.fallback();
      state.records.push(
        { id: "question", chatroom_id: roomId, role: "user", content: "Explain the exception", created_at: room.created_at },
        { id: "answer", chatroom_id: roomId, role: "assistant", content: "The exception requires approval.", status: "completed", created_at: room.created_at },
      );
      return route.fulfill({ contentType: "text/event-stream", body: aguiStream("The exception requires approval.") });
    });
    await page.goto(`/chat/${roomId}`);
    await expect(page.getByText(`Answer ${count - 1}`, { exact: true })).toBeVisible();
    const profiler = await page.context().newCDPSession(page);
    const samples: { phase: string; javascriptHeap: { usedSize: number }; dom: { documents: number; nodes: number }; frames: number }[] = [];
    async function sample(phase: string) {
      await profiler.send("HeapProfiler.collectGarbage");
      samples.push({ phase, javascriptHeap: await profiler.send("Runtime.getHeapUsage"), dom: await profiler.send("Memory.getDOMCounters"), frames: await page.locator("iframe").count() });
    }
    await sample("initial-window");
    await loadAll(page);
    await expect(page.locator("[data-answer]")).toHaveCount(count / 2);
    const parses = await page.evaluate(() => (window as unknown as { historyParses: number }).historyParses);
    const reads = state.reads.length;
    await page.getByRole("textbox", { name: "Your question" }).fill("Explain the exception");
    await page.getByRole("button", { name: "Send question" }).click();
    await expect(page.locator("#message-answer")).toContainText("The exception requires approval.");
    await expect(page.getByText("Explain the exception", { exact: true })).toHaveCount(1);
    await expect(page.locator("[data-answer]")).toHaveCount(count / 2 + 1);
    expect(state.reads.slice(reads)).toEqual([null]);
    const completionParses = (await page.evaluate(() => (window as unknown as { historyParses: number }).historyParses)) - parses;
    expect(completionParses).toBe(0);
    await expect(page.getByText("Question 0", { exact: true })).toHaveCount(1);
    await expect(page.getByRole("button", { name: "Load earlier messages", exact: true })).toHaveCount(0);
    for (const index of state.records.flatMap((message, index) => message.visualization_id ? [index] : [])) {
      const response = page.locator(`#message-${state.records[index].id}`);
      await response.evaluate(element => element.scrollIntoView({ block: "center" }));
      await expect(response.frameLocator("iframe").locator("output")).toHaveText("1200 USD");
    }
    await expect.poll(() => page.locator("iframe").count()).toBeLessThanOrEqual(4);
    await sample("loaded-and-visited");
    await page.getByRole("link", { name: "Documents", exact: true }).click();
    await expect(page.locator("iframe")).toHaveCount(0);
    await sample("left-room");
    expect(samples.at(-1)!.dom.documents).toBe(1);
    await testInfo.attach("history-measurements", { body: JSON.stringify({ count, completionReads: state.reads.slice(reads), completionParses, samples }), contentType: "application/json" });
  });
}

for (const olderFirst of [false, true]) {
  test(`new answer and older page preserve both results with older-first ${olderFirst}`, async ({ page }) => {
    const state = await conversation(page, 300);
    const stream = gate();
    const older = gate();
    const head = gate();
    const started = gate();
    const oldRequested = gate();
    const headRequested = gate();
    await page.route("**/api/copilotkit", async route => {
      if (route.request().postDataJSON()?.method === "info") return route.fallback();
      started.release();
      await stream.promise;
      state.records.push(
        { id: "question", chatroom_id: roomId, role: "user", content: "Explain the exception", created_at: room.created_at },
        { id: "answer", chatroom_id: roomId, role: "assistant", content: "The exception requires approval.", status: "completed", created_at: room.created_at },
      );
      return route.fulfill({ contentType: "text/event-stream", body: aguiStream("The exception requires approval.") });
    });
    await page.goto(`/chat/${roomId}`);
    await expect(page.getByText("Answer 299", { exact: true })).toBeVisible();
    const initialReads = state.reads.length;
    state.beforeRead = async before => {
      if (before) { oldRequested.release(); await older.promise; }
      else { headRequested.release(); await head.promise; }
    };
    await page.getByRole("textbox", { name: "Your question" }).fill("Explain the exception");
    await page.getByRole("button", { name: "Send question" }).click();
    await started.promise;
    await page.getByRole("button", { name: "Load earlier messages", exact: true }).click();
    await oldRequested.promise;
    const reading = page.getByText("Question 250", { exact: true });
    const before = (await reading.boundingBox())!.y;
    stream.release();
    await headRequested.promise;
    if (olderFirst) {
      older.release();
      await expect(page.getByText("Question 200", { exact: true })).toHaveCount(1);
      head.release();
    } else {
      head.release();
      await expect(page.locator("#message-answer")).toBeAttached();
      older.release();
    }
    await expect(page.locator("[data-answer]")).toHaveCount(51);
    for (const index of [200, 250, 299]) await expect(page.getByText(`${index % 2 ? "Answer" : "Question"} ${index}`, { exact: true })).toHaveCount(1);
    await expect(page.getByText("Explain the exception", { exact: true })).toHaveCount(1);
    await expect.poll(async () => Math.abs((await reading.boundingBox())!.y - before)).toBeLessThan(3);
    expect(state.reads.slice(initialReads)).toEqual([state.records[250].id, null]);
    state.beforeRead = async () => {};
    await page.getByRole("button", { name: "Load earlier messages", exact: true }).click();
    await expect(page.getByText("Question 150", { exact: true })).toHaveCount(1);
    expect(state.reads.at(-1)).toBe(state.records[200].id);
  });
}

test("full refresh updates old citations and catches up across multiple recent windows", async ({ page }) => {
  const state = await conversation(page, 150);
  const oldest = state.records[1];
  oldest.content += " [1]";
  oldest.citations = visualization().citations;
  await page.goto(`/chat/${roomId}`);
  await expect(page.getByText("Answer 149", { exact: true })).toBeVisible();
  await loadAll(page);
  oldest.citations[0].document_status = "inactive";
  await page.clock.install();
  await page.clock.fastForward(11_000);
  await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
  await expect(page.locator(`#message-${oldest.id}`).getByRole("group", { name: "Sources", exact: true }).getByRole("button", { name: /Source 1:.*switched off/ })).toHaveCount(1);
  const reads = state.reads.length;
  for (let index = 150; index < 215; index++) state.records.push({ ...state.records[0], id: `external-${index}`, content: `External question ${index}` });
  await page.route("**/api/copilotkit", route => {
    if (route.request().postDataJSON()?.method === "info") return route.fallback();
    state.records.push(
      { id: "question", chatroom_id: roomId, role: "user", content: "Continue", created_at: room.created_at },
      { id: "answer", chatroom_id: roomId, role: "assistant", content: "Continue with approval.", status: "completed", created_at: room.created_at },
    );
    return route.fulfill({ contentType: "text/event-stream", body: aguiStream("Continue with approval.") });
  });
  await page.getByRole("textbox", { name: "Your question" }).fill("Continue");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator("#message-answer")).toBeAttached();
  expect(state.reads.slice(reads)).toHaveLength(2);
  for (const index of [150, 175, 214]) await expect(page.getByText(`External question ${index}`, { exact: true })).toHaveCount(1);
  await expect(page.getByText("Question 0", { exact: true })).toHaveCount(1);
  await expect(page.getByRole("button", { name: "Load earlier messages", exact: true })).toHaveCount(0);
});

test("leaving a room aborts a slow history read", async ({ page }) => {
  const state = await conversation(page, 150);
  const slow = gate();
  const requested = gate();
  await page.goto(`/chat/${roomId}`);
  await expect(page.getByText("Answer 149", { exact: true })).toBeVisible();
  state.beforeRead = async () => { requested.release(); await slow.promise; };
  await page.getByRole("button", { name: "Load earlier messages", exact: true }).click();
  await requested.promise;
  const cancelled = page.waitForEvent("requestfailed", request => request.url().includes("/messages?"));
  await page.getByRole("link", { name: "Documents", exact: true }).click();
  await cancelled;
  slow.release();
  await expect(page.getByRole("region", { name: "Conversation", exact: true })).toHaveCount(0);
  state.beforeRead = async () => {};
  state.records.push({ id: "external-answer", chatroom_id: roomId, role: "assistant", content: "Saved while away.", status: "completed", created_at: room.created_at });
  await page.getByRole("link", { name: "New chat", exact: true }).click();
  await page.getByRole("link", { name: /^Revenue explorer/ }).click();
  const returned = page.getByRole("region", { name: "Conversation", exact: true });
  await expect(returned.getByText("Saved while away.", { exact: true })).toBeVisible();
  await expect(returned.getByText("Answer 149", { exact: true })).toBeVisible();
  await expect(page.getByRole("alert").filter({ hasText: "aborted" })).toHaveCount(0);
});

test("an empty cached room can discover more than one page of messages", async ({ page }) => {
  const state = await conversation(page, 0);
  await page.goto(`/chat/${roomId}`);
  await expect(page.getByText("Ask a work question.", { exact: false })).toBeVisible();
  await page.route("**/api/copilotkit", route => {
    if (route.request().postDataJSON()?.method === "info") return route.fallback();
    for (let index = 0; index < 61; index++) state.records.push({ id: `external-${index}`, chatroom_id: roomId, role: "user", content: `External question ${index}`, created_at: room.created_at });
    state.records.push(
      { id: "question", chatroom_id: roomId, role: "user", content: "Continue", created_at: room.created_at },
      { id: "answer", chatroom_id: roomId, role: "assistant", content: "Continue with approval.", status: "completed", created_at: room.created_at },
    );
    return route.fulfill({ contentType: "text/event-stream", body: aguiStream("Continue with approval.") });
  });
  await page.getByRole("textbox", { name: "Your question" }).fill("Continue");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator("#message-answer")).toBeAttached();
  await expect(page.getByText("External question 0", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Load earlier messages", exact: true }).click();
  await expect(page.getByText("External question 0", { exact: true })).toHaveCount(1);
  await expect(page.getByRole("button", { name: "Load earlier messages", exact: true })).toHaveCount(0);
});

test("a non-advancing catch-up preserves the answer and can recover with a full refresh", async ({ page }) => {
  const state = await conversation(page, 150);
  await page.goto(`/chat/${roomId}`);
  await expect(page.getByText("Answer 149", { exact: true })).toBeVisible();
  let broken = true;
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => broken
    ? route.fulfill({ json: { items: [state.records[0]], has_more: true } }) : route.fallback());
  await page.route("**/api/copilotkit", route => {
    if (route.request().postDataJSON()?.method === "info") return route.fallback();
    state.records.push(
      { id: "question", chatroom_id: roomId, role: "user", content: "Continue", created_at: room.created_at },
      { id: "answer", chatroom_id: roomId, role: "assistant", content: "Continue with approval.", status: "completed", created_at: room.created_at },
    );
    return route.fulfill({ contentType: "text/event-stream", body: aguiStream("Continue with approval.") });
  });
  await page.getByRole("textbox", { name: "Your question" }).fill("Continue");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "message history could not advance" })).toBeVisible();
  await expect(page.getByText("Continue with approval.", { exact: true })).toHaveCount(1);
  await expect(page.getByText("Answer 149", { exact: true })).toHaveCount(1);
  broken = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "message history could not advance" })).toHaveCount(0);
  await expect(page.locator("#message-answer")).toBeAttached();
  await expect(page.getByText("Continue", { exact: true })).toHaveCount(1);
});
