import { expect, test, type Page, type Route } from "@playwright/test";

import { aguiStream, mockApi, mockRooms } from "./fixtures";

const date = "2026-10-27T00:00:00Z";
const room = { id: "room", title: "Policy chat", title_source: "user", section_id: null, space_ids: ["finance"],
  documents: [], usage: { cost_usd: 0, input_tokens: 0, output_tokens: 0 },
  created_at: date, updated_at: date, last_message_at: date };

/** A room whose saved history `history` returns, newest first, with chat runs answered by `run`. */
async function conversation(page: Page, run: (route: Route) => Promise<void> | void, history: () => unknown[] = () => []) {
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => route.fulfill({ json: { items: history(), has_more: false } }));
  await page.route("**/api/copilotkit", (route) => route.request().postDataJSON()?.method === "info" ? route.fallback() : run(route));
}

async function ask(page: Page, question: string) {
  await page.getByRole("textbox", { name: "Your question" }).fill(question);
  await page.getByRole("button", { name: "Send question" }).click();
}

test("a chat request the runtime refuses says why and keeps the question", async ({ page }) => {
  await conversation(page, (route) => route.fulfill({ status: 503, json: { error: {
    code: "UNAVAILABLE", message: "The chat service is temporarily unavailable.", details: {} } } }));
  await page.goto("/chat/room");
  await ask(page, "Who approves travel?");
  await expect(page.getByText("The chat service is temporarily unavailable.").first()).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Your question" })).toHaveValue("Who approves travel?");
});

test("a chat run whose session ended signs out", async ({ page }) => {
  await conversation(page, (route) => route.fulfill({ status: 401, json: { error: { code: "UNAUTHORIZED", message: "Log in first.", details: null } } }));
  await page.goto("/chat/room");
  await ask(page, "Who approves travel?");
  await expect(page).toHaveURL(/\/login/);
});

test("a busy chat says an answer is still being written", async ({ page }) => {
  const busy = `data: ${JSON.stringify({ type: "RUN_ERROR", message: "Thread already running", code: "THREAD_ALREADY_RUNNING" })}\n\n`;
  await conversation(page, (route) => route.fulfill({ contentType: "text/event-stream", body: busy }));
  await page.goto("/chat/room");
  await ask(page, "Who approves travel?");
  await expect(page.getByText("An answer is still being written in this chat.", { exact: false }).first()).toBeVisible();
  await expect(page.getByText("Thread already running")).toHaveCount(0);
});

test("a question still answered after its page closed shows progress until the answer is saved", async ({ page }) => {
  const asked = { id: "question", chatroom_id: "room", role: "user", content: "Who approves travel?", created_at: new Date().toISOString() };
  const answer = { id: "answer", chatroom_id: "room", role: "assistant", content: "The finance lead approves travel.",
    status: "completed", created_at: new Date().toISOString() };
  let saved = false;
  const stops: unknown[] = [];
  await conversation(page, (route) => {
    stops.push(route.request().postDataJSON());
    return route.fulfill({ json: { stopped: true } });
  }, () => saved ? [answer, asked] : [asked]);
  await page.goto("/chat/room");
  await expect(page.getByRole("status").filter({ hasText: "Still answering your last question" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Send question" })).toHaveCount(0);
  await page.getByRole("button", { name: "Stop answer" }).click();
  await expect.poll(() => stops).toEqual([{ method: "agent/stop", params: { agentId: "default", threadId: "room" } }]);
  saved = true;
  await expect(page.getByText("The finance lead approves travel.", { exact: true })).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: "Still answering" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Send question" })).toBeVisible();
});

test("an answer saved after its run was cut off shows once it is saved", async ({ page }) => {
  const asked = { id: "question", chatroom_id: "room", role: "user", content: "Who approves travel?", created_at: new Date().toISOString() };
  const answer = { id: "answer", chatroom_id: "room", role: "assistant", content: "The finance lead approves travel.",
    status: "failed", user_message_id: "question", created_at: new Date().toISOString() };
  let history: unknown[] = [];
  await conversation(page, (route) => {
    // The API saves the question when the run starts and the answer after later reads.
    history = [asked];
    setTimeout(() => { history = [answer, asked]; }, 4000);
    return route.fulfill({ contentType: "text/event-stream", body: aguiStream("The finance lead", false) });
  }, () => history);
  await page.goto("/chat/room");
  await ask(page, "Who approves travel?");
  await expect(page.getByText("Waiting for saved history.")).toBeVisible();
  await expect(page.getByText("The finance lead approves travel.", { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Waiting for saved history.")).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Your question" })).toBeEnabled();
});

test("a history read that fails after a run ends is retried until the saved answer shows", async ({ page }) => {
  const asked = { id: "question", chatroom_id: "room", role: "user", content: "Who approves travel?", created_at: new Date().toISOString() };
  const answer = { id: "answer", chatroom_id: "room", role: "assistant", content: "The finance lead approves travel.",
    status: "failed", user_message_id: "question", created_at: new Date().toISOString() };
  let ran = false;
  let failures = 0;
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => {
    if (!ran) return route.fulfill({ json: { items: [], has_more: false } });
    // The connection drops for the reads right after the run, then the saved answer is there.
    if (failures++ < 2) return route.fulfill({ status: 503, json: { error: { code: "UNAVAILABLE", message: "Unavailable.", details: null } } });
    return route.fulfill({ json: { items: [answer, asked], has_more: false } });
  });
  await page.route("**/api/copilotkit", (route) => {
    if (route.request().postDataJSON()?.method === "info") return route.fallback();
    ran = true;
    return route.fulfill({ contentType: "text/event-stream", body: aguiStream("The finance lead", false) });
  });
  await page.goto("/chat/room");
  await ask(page, "Who approves travel?");
  await expect(page.getByText("The finance lead approves travel.", { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("textbox", { name: "Your question" })).toBeEnabled();
  // The saved question shows once.
  await expect(page.getByText("Who approves travel?", { exact: true })).toHaveCount(1);
});

test("pressing Enter twice starts one answer", async ({ page }) => {
  let runs = 0;
  await conversation(page, (route) => {
    runs += 1;
    return route.fulfill({ contentType: "text/event-stream", body: aguiStream("The finance lead approves travel.") });
  });
  await page.goto("/chat/room");
  const question = page.getByRole("textbox", { name: "Your question" });
  await question.fill("Who approves travel?");
  // Both presses arrive before React renders the first answer.
  await question.evaluate((node) => {
    for (let press = 0; press < 2; press++) node.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  });
  await expect(page.getByText("The finance lead approves travel.").first()).toBeVisible();
  expect(runs).toBe(1);
});

test("a question sent while an answer is being written says it has to wait", async ({ page }) => {
  let runs = 0;
  // The first answer never finishes, so the chat stays busy.
  await conversation(page, () => { runs += 1; return new Promise<void>(() => undefined); });
  await page.goto("/chat/room");
  await ask(page, "Who approves travel?");
  await expect.poll(() => runs).toBe(1);
  const question = page.getByRole("textbox", { name: "Your question" });
  await question.fill("And who pays for it?");
  await question.press("Enter");
  await expect(page.getByText("The answer in progress has to finish first.", { exact: true })).toBeVisible();
  await expect(question).toHaveValue("And who pays for it?");
  expect(runs).toBe(1);
});
