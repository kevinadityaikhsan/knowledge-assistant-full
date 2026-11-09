import { expect, test } from "@playwright/test";

import { mockApi } from "./fixtures";

const date = "2026-11-09T00:00:00Z";
const room = { id: "room", title: "Policy", title_source: "user", space_ids: ["finance"], documents: [],
  usage: { cost_usd: 0, input_tokens: 0, output_tokens: 0 }, created_at: date, updated_at: date, last_message_at: date };

test("drafts and feedback preserve parsed history and avoid reloading older pages", async ({ page }) => {
  await mockApi(page);
  await page.addInitScript(() => {
    const original = String.prototype.replace;
    const counter = window as unknown as { savedMarkdownParses: number };
    counter.savedMarkdownParses = 0;
    Object.defineProperty(String.prototype, "replace", { value: function (this: string, search: unknown, ...args: unknown[]) {
      if (search instanceof RegExp && search.source === "\\[(\\d+)\\]" && String(this).includes("Saved answer")) counter.savedMarkdownParses++;
      return Reflect.apply(original, this, [search, ...args]);
    } });
  });
  let reads = 0;
  await page.route("**/api/v1/chatrooms", (route) => route.fulfill({ json: { items: [room], max_chatrooms: 5 } }));
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => {
    reads++;
    const earlier = new URL(route.request().url()).searchParams.has("before");
    const id = earlier ? "older" : "latest";
    return route.fulfill({ json: { items: [
      { id, chatroom_id: "room", role: "assistant", content: `Saved answer ${id} with **policy details** [1].`, status: "completed", citations: [], feedback: null, created_at: date },
      { id: `question-${id}`, chatroom_id: "room", role: "user", content: `Question ${id}`, created_at: date },
    ], has_more: !earlier } });
  });
  await page.route("**/api/v1/messages/latest/feedback", (route) => route.request().method() === "DELETE"
    ? route.fulfill({ status: 204 })
    : route.fulfill({ json: { rating: "up", reason: null, comment: null, at: date } }));
  await page.goto("/chat/room");
  await page.getByRole("button", { name: "Load earlier messages", exact: true }).click();
  await expect(page.getByText("Question older", { exact: true })).toBeVisible();
  await page.waitForLoadState("networkidle");
  const parses = () => page.evaluate(() => (window as unknown as { savedMarkdownParses: number }).savedMarkdownParses);
  const before = await parses();
  expect(before).toBeGreaterThan(0);
  await page.getByRole("textbox", { name: "Your question", exact: true }).pressSequentially("Explain the approval limit");
  await page.getByRole("button", { name: "Helpful", exact: true }).last().click();
  const clear = page.getByRole("button", { name: /Remove.*helpful/ }).last();
  await expect(clear).toHaveAttribute("aria-pressed", "true");
  await clear.click();
  await expect(page.getByRole("button", { name: "Helpful", exact: true })).toHaveCount(2);
  expect(reads).toBe(2);
  expect(await parses()).toBe(before);
  await expect(page.getByText("Question older", { exact: true })).toBeVisible();
});

for (const remove of [false, true]) {
  test(`a stale history response cannot undo ${remove ? "cleared" : "new"} feedback`, async ({ page }) => {
    await mockApi(page);
    let feedback: { rating: "up"; reason: null; comment: null; at: string } | null = remove
      ? { rating: "up", reason: null, comment: null, at: date } : null;
    let reads = 0;
    let release!: () => void;
    const blocked = new Promise<void>((resolve) => { release = resolve; });
    await page.route("**/api/v1/chatrooms", (route) => route.fulfill({ json: { items: [room], max_chatrooms: 5 } }));
    await page.route("**/api/v1/chatrooms/room/messages?**", async (route) => {
      const current = ++reads;
      const snapshot = feedback;
      if (current === 2) await blocked;
      await route.fulfill({ json: { items: [{ id: "answer", chatroom_id: "room", role: "assistant", status: "completed",
        content: "Saved answer.", citations: [], feedback: snapshot, created_at: date }], has_more: false } });
    });
    await page.route("**/api/v1/messages/answer/feedback", (route) => {
      feedback = remove ? null : { rating: "up", reason: null, comment: null, at: date };
      return remove ? route.fulfill({ status: 204 }) : route.fulfill({ json: feedback });
    });
    await page.goto("/chat/room");
    await expect(page.getByText("Saved answer.", { exact: true })).toBeVisible();
    await page.clock.install();
    await page.clock.fastForward(11_000);
    const refreshing = page.waitForRequest((request) => request.url().includes("/messages?"));
    await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
    await refreshing;
    await page.getByRole("button", { name: remove ? /Remove.*helpful/ : "Helpful", exact: !remove }).click();
    await expect.poll(() => reads).toBe(3);
    release();
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("button", { name: remove ? "Helpful" : /Remove.*helpful/, exact: remove })).toBeVisible();
  });
}
