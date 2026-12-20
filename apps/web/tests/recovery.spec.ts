import { expect, test, type Page } from "@playwright/test";

import { aguiStream, document as documentFixture, mockApi, mockRooms } from "./fixtures";

const date = "2026-10-27T00:00:00Z";
const room = { id: "room", title: "Policy chat", title_source: "user", section_id: null, space_ids: ["finance"],
  documents: [], usage: { cost_usd: 0, input_tokens: 0, output_tokens: 0 },
  created_at: date, updated_at: date, last_message_at: date };
const unavailable = { error: { code: "UNAVAILABLE", message: "The service is temporarily unavailable.", details: null } };

async function conversation(page: Page) {
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => route.fulfill({ json: { items: [], has_more: false } }));
}

test("full document lists distinguish failure from an empty result and retry", async ({ page }) => {
  const state = await mockApi(page);
  state.failure = "documents";
  await page.goto("/documents/all");
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toContainText("temporarily unavailable");
  await expect(page.getByText("No documents match.", { exact: true })).toHaveCount(0);
  state.failure = "";
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("button", { name: "Policy.pdf", exact: true })).toBeVisible();
});

test("a document page past the end moves to the last page", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/documents?**", (route) => {
    const current = Number(new URL(route.request().url()).searchParams.get("page"));
    return route.fulfill({ json: { items: current === 2 ? [] : [documentFixture], total: 1, page: current, page_size: 20 } });
  });
  await page.goto("/documents/all?page=2");
  await expect(page).toHaveURL(/\/documents\/all$/);
  await expect(page.getByRole("button", { name: "Policy.pdf", exact: true })).toBeVisible();
});

test("a revoked upload session signs out consistently with JSON requests", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/documents", (route) => route.request().method() === "POST"
    ? route.fulfill({ status: 401, json: { error: { code: "UNAUTHORIZED", message: "Log in first.", details: null } } })
    : route.fallback());
  await page.goto("/documents");
  await page.locator('input[type="file"]').first().setInputFiles({ name: "Policy.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF fixture") });
  await page.getByRole("dialog", { name: "Upload documents" }).getByRole("button", { name: "Upload file", exact: true }).click();
  await expect(page).toHaveURL(/\/login/);
});

for (const path of ["/chat", "/change-password"]) {
  test(`initial profile failure offers recovery on ${path}`, async ({ page }) => {
    await mockApi(page);
    let failed = true;
    await page.route("**/api/v1/me", (route) => failed ? route.fulfill({ status: 503, json: unavailable }) : route.fallback());
    await page.goto(path);
    await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toContainText("temporarily unavailable");
    failed = false;
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toHaveCount(0);
    await expect(path === "/chat" ? page.getByRole("textbox", { name: "Your question" }) : page.getByLabel("Current password", { exact: true })).toBeVisible();
  });
}

test("failed room metadata does not open a new chat at an existing room URL", async ({ page }) => {
  await conversation(page);
  let failed = true;
  await page.route("**/api/v1/chatrooms/room", (route) => failed ? route.fulfill({ status: 503, json: unavailable }) : route.fallback());
  await page.goto("/chat/room");
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toContainText("temporarily unavailable");
  await expect(page.getByRole("textbox", { name: "Your question" })).toHaveCount(0);
  failed = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("textbox", { name: "Your question" })).toBeVisible();
});

test("failed history is retryable and does not claim the conversation is empty", async ({ page }) => {
  await conversation(page);
  let failed = true;
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => failed ? route.fulfill({ status: 503, json: unavailable }) : route.fallback());
  await page.goto("/chat/room");
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toContainText("temporarily unavailable");
  await expect(page.getByText("Ask a work question.", { exact: false })).toHaveCount(0);
  failed = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("Ask a work question.", { exact: false })).toBeVisible();
});

for (const recovery of ["retry", "automatic"]) {
test(`a completed stream survives a failed history read and ${recovery} recovery`, async ({ page }) => {
  await conversation(page);
  let received = false;
  let failed = false;
  const answer = "The policy allows this request.";
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => failed
    ? route.fulfill({ status: 503, json: unavailable })
    : route.fulfill({ json: { items: received ? [
      { id: "answer", role: "assistant", content: answer, status: "completed", created_at: date, citations: [], suggestions: [], feedback: null },
      { id: "question", role: "user", content: "What is allowed?", created_at: date },
    ] : [], has_more: false } }));
  await page.route("**/api/copilotkit", (route) => {
    if (route.request().postDataJSON()?.method === "info") return route.fallback();
    received = true;
    failed = true;
    return route.fulfill({ contentType: "text/event-stream", body:
      aguiStream(answer) });
  });
  await page.goto("/chat/room");
  await expect(page.getByText("Ask a work question.", { exact: false })).toBeVisible();
  await page.getByRole("textbox", { name: "Your question" }).fill("What is allowed?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toContainText("temporarily unavailable");
  await expect(page.getByText(answer, { exact: true })).toBeVisible();
  failed = false;
  if (recovery === "automatic") {
    await page.clock.install();
    await page.clock.fastForward(11_000);
    await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
  } else await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toHaveCount(0);
  await expect(page.getByText(answer, { exact: true })).toHaveCount(1);
  await expect(page.getByText("What is allowed?", { exact: true })).toHaveCount(1);
  await page.getByRole("textbox", { name: "Your question" }).fill("Another question");
  await expect(page.getByRole("button", { name: "Send question" })).toBeEnabled();
});
}

test("document deep links wait for their requested scope before sending", async ({ page }) => {
  await mockApi(page);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/v1/documents/linked", async (route) => {
    await gate;
    await route.fulfill({ json: { ...documentFixture, id: "linked" } });
  });
  const bodies: unknown[] = [];
  await page.route(/\/api\/v1\/chatrooms(?:\?.*)?$/, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    bodies.push(route.request().postDataJSON());
    return route.fulfill({ status: 503, json: unavailable });
  });
  await page.goto("/chat?document=linked&q=What%20is%20allowed");
  await expect(page.getByText("Loading the selected document…")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send question" })).toBeDisabled();
  await page.getByRole("textbox", { name: "Your question" }).press("Enter");
  expect(bodies).toEqual([]);
  release();
  await expect(page.getByRole("button", { name: "Send question" })).toBeEnabled();
  await page.getByRole("button", { name: "Send question" }).click();
  await expect.poll(() => bodies).toEqual([{ document_ids: ["linked"] }]);
});

for (const status of ["failed", "inactive"]) {
  test(`an unavailable linked document requires an explicit scope change: ${status}`, async ({ page }) => {
    await mockApi(page);
    await page.route("**/api/v1/documents/linked", (route) => status === "failed"
      ? route.fulfill({ status: 503, json: unavailable })
      : route.fulfill({ json: { ...documentFixture, id: "linked", status } }));
    await page.goto("/chat?document=linked&q=Question");
    await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toBeVisible();
    await expect(page.getByRole("button", { name: "Send question" })).toBeDisabled();
    await page.getByRole("button", { name: "Search the selected spaces instead" }).click();
    await expect(page.getByRole("button", { name: "Send question" })).toBeEnabled();
  });
}

test("an empty document link asks for no document and leaves the scope open", async ({ page }) => {
  await mockApi(page);
  const asked: string[] = [];
  await page.route("**/api/v1/documents/", (route) => { asked.push(route.request().url()); return route.fulfill({ status: 404, json: unavailable }); });
  await page.goto("/chat?document=&q=Question");
  await expect(page.getByRole("button", { name: "Send question" })).toBeEnabled();
  expect(asked).toEqual([]);
});

test("the start page says when the spaces can't be read, and asks once they can", async ({ page }) => {
  await mockApi(page);
  let down = true;
  await page.route("**/api/v1/spaces", (route) => down ? route.fulfill({ status: 503, json: unavailable }) : route.fallback());
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Your question" }).fill("What is the allowance?");
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toBeVisible();
  await expect(page.getByRole("button", { name: "Send question" })).toBeDisabled();
  down = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("button", { name: "Send question" })).toBeEnabled();
});

test("a chat opened from a document names it as the place answers look", async ({ page }) => {
  await mockApi(page);
  await page.goto("/chat?document=document");
  await expect(page.getByRole("button", { name: "Look in: Policy.pdf" })).toBeVisible();
});

test("the chat document picker can retry a failed lookup", async ({ page }) => {
  const state = await mockApi(page);
  state.failure = "documents";
  await page.goto("/chat");
  await page.getByRole("button", { name: /^Look in/ }).click();
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toContainText("temporarily unavailable");
  state.failure = "";
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("checkbox", { name: "Policy.pdf", exact: true })).toBeVisible();
});

test("upload batch membership is fixed until the active batch completes", async ({ page }) => {
  await mockApi(page);
  let release!: () => void;
  let entered!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  const arrived = new Promise<void>((resolve) => { entered = resolve; });
  const uploaded: string[] = [];
  await page.route("**/api/v1/documents", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const filename = route.request().postDataBuffer()!.toString().match(/filename="([^"]+)"/)![1];
    uploaded.push(filename);
    if (uploaded.length === 1) { entered(); await gate; }
    return route.fulfill({ status: 201, json: { ...documentFixture, id: filename, filename } });
  });
  await page.goto("/documents");
  await page.locator('input[type="file"]').first().setInputFiles(
    ["A.pdf", "B.pdf", "C.pdf"].map((name) => ({ name, mimeType: "application/pdf", buffer: Buffer.from("%PDF fixture") })),
  );
  const dialog = page.getByRole("dialog", { name: "Upload documents" });
  await dialog.getByRole("button", { name: "Upload 3 files" }).click();
  await arrived;
  await expect(dialog.getByRole("button", { name: "Remove B.pdf" })).toBeDisabled();
  release();
  await expect.poll(() => uploaded).toEqual(["A.pdf", "B.pdf", "C.pdf"]);
  await expect(dialog.getByRole("button", { name: "Done", exact: true })).toBeEnabled();
});

for (const width of [390, 1440]) {
test(`admin selectors identify both their purpose and account at ${width}px`, async ({ page }) => {
  await page.setViewportSize({ width, height: 900 });
  await mockApi(page);
  await page.route("**/api/v1/users?**", (route) => route.fulfill({ json: { items: [
    { id: "user", name: "Employee", email: "employee@example.com", group_id: "default", role: "user", is_active: true,
      must_change_password: false, created_at: date, daily_cost_limit_usd: null, usage_today: { cost_usd: 0, limit_usd: 1 }, usage_total: { cost_usd: 0, input_tokens: 0, output_tokens: 0 } },
  ], total: 1 } }));
  await page.goto("/admin/users");
  await expect(page.getByRole("combobox", { name: "Group for Employee" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Role for Employee" })).toBeVisible();
  await page.getByRole("button", { name: "New user" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("combobox", { name: "Group", exact: true })).toBeVisible();
  await expect(dialog.getByRole("combobox", { name: "Role", exact: true })).toBeVisible();
});
}

test("a cached room-list error preserves a new-chat draft and document selection", async ({ page }) => {
  await mockApi(page);
  let failed = false;
  await page.route(/\/api\/v1\/chatrooms(?:\?.*)?$/, (route) => failed ? route.fulfill({ status: 503, json: unavailable }) : route.fallback());
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Your question" }).fill("Keep this draft");
  await page.getByRole("button", { name: /^Look in/ }).click();
  await page.getByRole("checkbox", { name: "Policy.pdf" }).check();
  await page.keyboard.press("Escape");
  failed = true;
  await page.clock.install();
  await page.clock.fastForward(11_000);
  await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Your question" })).toHaveValue("Keep this draft");
  await expect(page.getByRole("button", { name: "Look in: Policy.pdf" })).toBeVisible();
  failed = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("textbox", { name: "Your question" })).toHaveValue("Keep this draft");
  await expect(page.getByRole("button", { name: "Look in: Policy.pdf" })).toBeVisible();
});

test("partial stream text waits for a new saved answer when done is absent", async ({ page }) => {
  await conversation(page);
  let saved = false;
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => route.fulfill({ json: {
    items: saved ? [
      { id: "answer", role: "assistant", content: "Partial text", status: "failed", user_message_id: "question", created_at: date, citations: [], suggestions: [] },
      { id: "question", role: "user", content: "Question", created_at: date },
    ] : [], has_more: false,
  } }));
  await page.route("**/api/copilotkit", (route) => route.request().postDataJSON()?.method === "info" ? route.fallback() : route.fulfill({ contentType: "text/event-stream",
    body: aguiStream("Partial text", false) }));
  await page.goto("/chat/room");
  await expect(page.getByText("Ask a work question.", { exact: false })).toBeVisible();
  await page.getByRole("textbox", { name: "Your question" }).fill("Question");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Partial text", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Reload history" })).toBeVisible();
  await page.getByRole("textbox", { name: "Your question" }).fill("Next");
  await expect(page.getByRole("button", { name: "Send question" })).toBeDisabled();
  saved = true;
  await page.getByRole("button", { name: "Reload history" }).click();
  await expect(page.getByRole("button", { name: "Send question" })).toBeEnabled();
  await expect(page.getByText("Partial text", { exact: true })).toHaveCount(1);
});

test("retrying cached history cannot clear an active answer", async ({ page }) => {
  await conversation(page);
  let failed = false;
  let release!: () => void;
  let entered!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  const arrived = new Promise<void>((resolve) => { entered = resolve; });
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => failed ? route.fulfill({ status: 503, json: unavailable }) : route.fallback());
  await page.route("**/api/copilotkit", async (route) => {
    if (route.request().postDataJSON()?.method === "info") return route.fallback();
    entered();
    await gate;
    return route.fulfill({ contentType: "text/event-stream", body: aguiStream("Partial text", false) });
  });
  await page.goto("/chat/room");
  await expect(page.getByText("Ask a work question.", { exact: false })).toBeVisible();
  failed = true;
  await page.clock.install();
  await page.clock.fastForward(11_000);
  await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toBeVisible();
  await page.getByRole("textbox", { name: "Your question" }).fill("Question");
  await page.getByRole("button", { name: "Send question" }).click();
  await arrived;
  failed = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await page.getByRole("textbox", { name: "Your question" }).fill("Next");
  await expect(page.getByRole("button", { name: "Stop answer" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Send question" })).toHaveCount(0);
  release();
  await expect(page.getByText("Partial text", { exact: true })).toBeVisible();
});

test("older paginated answers cannot confirm an interrupted current answer", async ({ page }) => {
  await conversation(page);
  let saved = false;
  const anchor = { id: "anchor", role: "assistant", content: "Existing answer", status: "completed", created_at: date, citations: [], suggestions: [] };
  await page.route("**/api/v1/chatrooms/room/messages?**", (route) => {
    const before = new URL(route.request().url()).searchParams.get("before");
    const items = before ? [
      { ...anchor, id: "old-answer", content: "Old saved answer", user_message_id: "old-question" },
      { id: "old-question", role: "user", content: "Question", created_at: date },
    ] : saved ? [
      { ...anchor, id: "current-answer", content: "Partial text", status: "failed", user_message_id: "question" },
      { id: "current-question", role: "user", content: "Question", created_at: date }, anchor,
    ] : [anchor];
    return route.fulfill({ json: { items, has_more: !before } });
  });
  await page.route("**/api/copilotkit", (route) => route.request().postDataJSON()?.method === "info" ? route.fallback() : route.fulfill({ contentType: "text/event-stream",
    body: aguiStream("Partial text", false) }));
  await page.goto("/chat/room");
  await expect(page.getByText("Existing answer", { exact: true })).toBeVisible();
  await page.getByRole("textbox", { name: "Your question" }).fill("Question");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByRole("button", { name: "Reload history" })).toBeVisible();
  await page.getByRole("button", { name: "Load earlier messages" }).click();
  await expect(page.getByText("Old saved answer", { exact: true })).toBeVisible();
  await expect(page.getByText("Partial text", { exact: true })).toBeVisible();
  await page.getByRole("textbox", { name: "Your question" }).fill("Next");
  await expect(page.getByRole("button", { name: "Send question" })).toBeDisabled();
  saved = true;
  await page.getByRole("button", { name: "Reload history" }).click();
  await expect(page.getByRole("button", { name: "Send question" })).toBeEnabled();
  await expect(page.getByText("Partial text", { exact: true })).toHaveCount(1);
});

for (const width of [390, 1440]) {
  test(`a file of another format says which formats to save it as at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 800 });
    await mockApi(page);
    await page.goto("/documents");
    const input = page.locator('input[type="file"]').first();
    await expect(input).toHaveAttribute("accept", ".pdf,.docx,.doc,.xlsx,.xls,.pptx,.ppt,.csv");
    const names = ["Scan.jpg", "Notes.txt", "Policy.doc", "Deck.pptx"];
    await input.setInputFiles(names.map((name) => ({ name, mimeType: "", buffer: Buffer.from("fixture") })));
    const dialog = page.getByRole("dialog", { name: "Upload documents" });
    await expect(dialog.getByText("Only PDF, Word, Excel, PowerPoint and CSV files are accepted.")).toHaveCount(2);
    // The accepted files of the same batch can still be sent.
    await expect(dialog.getByRole("button", { name: "Upload 2 files", exact: true })).toBeEnabled();
    await page.screenshot({ path: info.outputPath("formats.png") });
  });
}

test("a batch whose every upload failed can be tried again", async ({ page }) => {
  await mockApi(page);
  const uploaded: string[] = [];
  await page.route("**/api/v1/documents", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const filename = route.request().postDataBuffer()!.toString().match(/filename="([^"]+)"/)![1];
    uploaded.push(filename);
    return uploaded.length === 1
      ? route.fulfill({ status: 409, json: { error: { code: "DOCUMENT_ALREADY_UPLOADED", message: 'This file is already in this space as "Policy.pdf".', details: null } } })
      : route.fulfill({ status: 201, json: { ...documentFixture, id: filename, filename } });
  });
  await page.goto("/documents");
  const file = (name: string) => ({ name, mimeType: "application/pdf", buffer: Buffer.from("%PDF fixture") });
  await page.locator('input[type="file"]').first().setInputFiles(file("A.pdf"));
  const dialog = page.getByRole("dialog", { name: "Upload documents" });
  await dialog.getByRole("button", { name: "Upload file", exact: true }).click();
  await expect(dialog.getByText('This file is already in this space as "Policy.pdf".')).toBeVisible();
  await dialog.locator('input[type="file"]').setInputFiles(file("B.pdf"));
  await dialog.getByRole("button", { name: "Upload file", exact: true }).click();
  await expect.poll(() => uploaded).toEqual(["A.pdf", "B.pdf"]);
});
