import { expect, test } from "@playwright/test";

import { document as documentFixture, mockApi } from "./fixtures";

for (const view of ["roles", "rules"]) {
  test(`${view} uses one contextual toolbar and preserves the view when changing spaces`, async ({ page }) => {
    await mockApi(page);
    const mapRequests: string[] = [];
    page.on("request", (request) => {
      if (new URL(request.url()).pathname.endsWith("/graph")) mapRequests.push(request.url());
    });
    await page.goto(`/graph/finance?view=${view}`);
    const controls = page.getByRole("group", { name: "Knowledge graph controls", exact: true });
    await expect(controls.getByRole("textbox", { name: `Filter ${view}` })).toBeVisible();
    expect((await controls.boundingBox())!.height).toBeLessThanOrEqual(56);
    await expect(controls.getByRole("button", { name: "Connect", exact: true })).toHaveCount(0);
    await expect(controls.getByPlaceholder("Find a role, form or rule…")).toHaveCount(0);
    const space = controls.getByRole("combobox", { name: "Knowledge space" });
    const positions = await Promise.all([space, controls.getByRole("group", { name: "View", exact: true }),
      controls.getByRole("textbox", { name: `Filter ${view}` })].map((element) => element.boundingBox()));
    expect(Math.max(...positions.map((box) => box!.y)) - Math.min(...positions.map((box) => box!.y))).toBeLessThan(6);
    await space.click();
    await page.getByRole("option", { name: "HR", exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`/graph/hr\\?view=${view}`));
    expect(mapRequests).toEqual([]);
  });
}

test("document scope remains visible and applies to the selected graph view", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 844 });
  const state = await mockApi(page);
  const filename = "Long policy document filename ".repeat(8) + ".pdf";
  state.document = { ...documentFixture, filename };
  await page.goto("/graph/finance?view=roles");
  await page.getByRole("combobox", { name: "Document scope: All documents", exact: true }).click();
  const option = page.getByRole("option", { name: filename, exact: true });
  await expect(option).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  await option.click();
  await expect(page).toHaveURL(/view=roles&document=document/);
  await expect(page.getByRole("combobox", { name: `Document scope: ${filename}`, exact: true })).toBeVisible();
});

test("an unavailable document scope list retries when reopened", async ({ page }) => {
  await mockApi(page);
  let unavailable = true;
  await page.route("**/api/v1/documents?**", (route) => route.fulfill(unavailable ? {
    status: 503, json: { error: { code: "UNAVAILABLE", message: "Try again.", details: null } },
  } : { json: { items: [documentFixture], total: 1, page: 1, page_size: 100 } }));
  await page.goto("/graph/finance?view=roles");
  const picker = page.getByRole("combobox", { name: "Document scope: All documents", exact: true });
  await picker.click();
  await expect(page.getByRole("option", { name: "List unavailable. Reopen to retry.", exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  unavailable = false;
  await picker.click();
  await expect(page.getByRole("option", { name: "Policy.pdf", exact: true })).toBeVisible();
});

for (const width of [360, 768, 1440]) {
  test(`a selected document offers a visible route back to the complete graph at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    await page.goto("/graph/finance?view=map&document=document&entity=entity-1&with=entity-2&fact=fact&expand=entity-3&depth=2");
    const back = page.getByRole("button", { name: "Back to full graph", exact: true });
    await expect(back).toBeInViewport();
    if (width === 360) {
      await page.goto("/graph/finance?view=map&document=document&depth=2");
      await page.getByRole("group", { name: "View", exact: true }).getByRole("button", { name: "Details", exact: true }).click();
    }
    await back.click();
    await expect(page).toHaveURL(/\/graph\/finance\?view=map&depth=2$/);
    await expect(back).toHaveCount(0);
    await expect(page.getByRole("combobox", { name: "Document scope: All documents", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Zoom in", exact: true })).toBeVisible();
    const toolbar = page.getByRole("group", { name: "Knowledge graph controls", exact: true });
    const before = (await toolbar.boundingBox())!;
    const scope = page.getByRole("combobox", { name: /^Document scope:/ });
    const beforeScope = (await scope.boundingBox())!;
    await scope.click();
    await page.getByRole("option", { name: "Policy.pdf", exact: true }).click();
    await expect(back).toBeVisible();
    const after = (await toolbar.boundingBox())!;
    expect(after.y).toBe(before.y);
    expect(after.height).toBe(before.height);
    const afterScope = (await scope.boundingBox())!;
    expect(afterScope.x).toBe(beforeScope.x);
    expect(afterScope.width).toBe(beforeScope.width);
    await expect(page.getByRole("navigation", { name: "Graph position", exact: true })).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}

for (const width of [360, 1024, 1440]) {
  test(`document groups remain readable and aligned at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    const indexed = new Date(Date.now() - 21 * 86400000).toISOString();
    const documents = [1, 18, 1000].map((page_count) => ({
      ...documentFixture, id: `document-${page_count}`, filename: `Policy with a long descriptive filename ${page_count}.pdf`, page_count,
      uploaded_by: { user_id: "uploader", name: "Kevin Aditya Ikhsan" },
      processing: { ...documentFixture.processing, finished_at: indexed },
    }));
    await page.route("**/api/v1/documents/document-*", (route) => route.fulfill({ json: documents[0] }));
    await page.route("**/api/v1/documents?**", (route) => {
      const statuses = new URL(route.request().url()).searchParams.getAll("status");
      const items = statuses.includes("indexed") ? documents : [];
      return route.fulfill({ json: { items, total: items.length, page: 1, page_size: 100 } });
    });
    await page.goto("/documents");
    const active = page.getByRole("region", { name: "Active", exact: true });
    const rows = active.getByRole("listitem");
    await expect(rows).toHaveCount(3);
    const positions: number[] = [];
    for (const row of await rows.all()) {
      await expect(row.getByText("Kevin Aditya Ikhsan", { exact: true })).toHaveAttribute("title", "Kevin Aditya Ikhsan");
      const date = row.locator('dd[title="Indexed 3 weeks ago"]');
      expect((await date.boundingBox())!.height).toBeLessThanOrEqual(20);
      const length = row.locator("dt").getByText("Length", { exact: true }).locator("..").locator("dd");
      positions.push((await length.boundingBox())!.x);
      expect(await row.evaluate((element) => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    }
    expect(Math.max(...positions) - Math.min(...positions)).toBeLessThan(1);
    const spaces = page.getByRole("region", { name: "Knowledge spaces", exact: true });
    if (width >= 1024) expect((await spaces.boundingBox())!.x).toBeGreaterThan((await active.boundingBox())!.x + (await active.boundingBox())!.width);
    else expect((await spaces.boundingBox())!.y).toBeLessThan((await active.boundingBox())!.y);
    await rows.first().getByRole("button", { name: documents[0].filename, exact: true }).click();
    await expect(page.getByRole("dialog").getByRole("heading", { name: documents[0].filename, exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}

test("an empty review queue leaves space for active documents on phones", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await mockApi(page);
  await page.goto("/documents");
  const review = page.getByRole("region", { name: "Pending review", exact: true });
  await expect(review.getByText("Nothing is waiting for review.", { exact: true })).toBeVisible();
  expect((await review.boundingBox())!.height).toBeLessThan(110);
});

test("regular users can read and open document rows without admin controls", async ({ page }) => {
  const state = await mockApi(page);
  state.me = { ...state.me, user: { ...state.me.user, role: "user" } };
  await page.goto("/documents");
  const row = page.getByRole("region", { name: "Active", exact: true }).getByRole("listitem");
  await expect(row.getByRole("switch")).toHaveCount(0);
  await expect(row.getByText("Admin", { exact: true })).toBeVisible();
  await expect(row.getByRole("link", { name: "Open the page of Policy.pdf", exact: true })).toBeVisible();
  await page.setViewportSize({ width: 360, height: 800 });
  expect(await row.evaluate((element) => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
  await row.getByRole("button", { name: "Policy.pdf", exact: true }).click();
  await expect(page.getByRole("dialog").getByRole("heading", { name: "Policy.pdf", exact: true })).toBeVisible();
});

test("document overview has one filename and separates actors from timestamps", async ({ page }) => {
  await mockApi(page);
  await page.goto("/document/document");
  await expect(page.locator("main").getByText("Policy.pdf", { exact: true })).toHaveCount(1);
  const heading = page.getByRole("heading", { name: "Policy.pdf", exact: true });
  const summary = page.getByRole("region", { name: "Summary", exact: true });
  expect((await summary.boundingBox())!.y - (await heading.boundingBox())!.y).toBeLessThan(160);
  const activity = page.locator("dl").filter({ has: page.locator("dt").getByText("Uploaded", { exact: true }) });
  await expect(activity.locator("time")).toHaveCount(3);
  await expect(activity.locator("br")).toHaveCount(0);
});

test("a failed indexing attempt is not presented as a successful indexing date", async ({ page }) => {
  const state = await mockApi(page);
  state.document = { ...documentFixture, status: "failed" };
  await page.goto("/document/document");
  await expect(page.locator("dt").getByText("Attempt ended", { exact: true })).toBeVisible();
  await expect(page.locator("dt").getByText("Indexed", { exact: true })).toHaveCount(0);
});

test("document rows use the same readable processing labels as the indexing record", async ({ page }) => {
  const state = await mockApi(page);
  state.document = { ...documentFixture, status: "processing", processing: {
    ...documentFixture.processing, stage: "conflicts", finished_at: null,
  } };
  await page.goto("/documents/all");
  await expect(page.getByText("Checking for conflicts", { exact: true }).filter({ visible: true })).toBeVisible();
});

for (const width of [320, 360, 768]) {
  test(`chat sources and send control remain accessible at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await mockApi(page);
    await page.goto("/chat");
    const question = page.getByRole("textbox", { name: "Your question", exact: true });
    const picker = page.getByRole("button", { name: "Docs: choose documents", exact: true });
    await expect(picker).toBeVisible();
    const bounds = await picker.evaluate((element) => {
      const box = element.getBoundingClientRect();
      const form = element.closest("form")!.getBoundingClientRect();
      return { left: box.left >= form.left, right: box.right <= form.right };
    });
    expect(bounds).toEqual({ left: true, right: true });
    const send = page.getByRole("button", { name: "Send question", exact: true });
    expect((await send.boundingBox())!.y).toBeLessThan((await picker.boundingBox())!.y);
    await question.fill("Find the policy");
    await expect(send).toBeEnabled();
    await picker.click();
    await expect(page.getByRole("heading", { name: "Answer only from these documents", exact: true })).toBeVisible();
    await page.getByRole("checkbox", { name: "Policy.pdf", exact: true }).check();
    await expect(page.getByRole("button", { name: "1 document selected", exact: true })).toBeVisible();
  });
}

test.describe("existing chat sources", () => {
  test.use({ hasTouch: true, isMobile: true });

  for (const width of [360, 768, 1440]) {
    test(`stay in the composer at ${width}px on touch screens`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await mockApi(page);
      const date = "2026-10-27T00:00:00Z";
      const chatroom = {
        id: "room", title: "Travel policy review", space_ids: ["finance"], documents: [],
        usage: { cost_usd: 0, input_tokens: 0, output_tokens: 0 },
        created_at: date, updated_at: date, last_message_at: null,
      };
      await page.route("**/api/v1/chatrooms", (route) => route.fulfill({ json: { items: [chatroom], max_chatrooms: 5 } }));
      await page.route("**/api/v1/chatrooms/room/messages?**", (route) => route.fulfill({ json: { items: [], has_more: false } }));
      await page.goto("/chat/room");
      const picker = page.getByRole("button", { name: "Docs: choose documents", exact: true });
      await expect(picker).toBeVisible();
      await expect(picker).toHaveCount(1);
      expect(await picker.evaluate((element) => Boolean(element.closest("form")))).toBe(true);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
      await picker.click();
      await expect(page.getByRole("heading", { name: "Answer only from these documents", exact: true })).toBeVisible();
    });
  }
});

for (const width of [360, 768, 1440]) {
  test(`Insights groups coverage, spaces, frequency and recency into aligned fields at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    await page.route("**/api/v1/insights/gaps?**", (route) => route.fulfill({ json: [
      { kind: "none", question: "What is the approval limit?", missing: "The limit.", space_ids: ["finance"], count: 1, last_at: "2026-10-27T00:00:00Z" },
      { kind: "outside", question: "What is tomorrow's weather?", missing: null, space_ids: ["finance", "hr", "marketing"], count: 110, last_at: "2026-10-27T00:00:00Z" },
    ] }));
    await page.goto("/admin/insights");
    const metadata = page.getByRole("listitem").locator('dl[aria-label="Question activity"]');
    await expect(metadata).toHaveCount(2);
    for (const item of await metadata.all()) {
      await expect(item.locator("dt")).toHaveText(["Asked", "Last asked"]);
      expect(await item.evaluate((element) => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
      expect((await item.boundingBox())!.height).toBeLessThan(width < 640 ? 100 : 60);
    }
    await expect(metadata.first().locator("dd").first()).toHaveText("1 time");
    await expect(metadata.last().locator("dd").first()).toHaveText("110 times");
    await expect(page.getByText("Not covered", { exact: true })).toBeVisible();
    await expect(page.getByText("Outside the spaces", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "Ask it again", exact: true })).toHaveCount(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}

test("Insights puts the question before its metadata and contains long document actions", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 844 });
  await mockApi(page);
  const date = "2026-10-27T00:00:00Z";
  await page.route("**/api/v1/insights/gaps?**", (route) => route.fulfill({ json: [{
    kind: "none", question: "What is the travel approval limit?", missing: "The approval limit.",
    space_ids: ["finance"], count: 3, last_at: date,
  }] }));
  const filename = "A very long policy document filename ".repeat(8) + ".pdf";
  await page.route("**/api/v1/insights/conflicts?**", (route) => route.fulfill({ json: [{
    id: "conflict", space_id: "finance", entity: { id: "entity", name: "Travel", type: "concept" },
    predicate: "has_limit", statements: ["a", "b"].map((id) => ({
      document_id: id, filename, page: 1, statement: "The travel limit is USD 100.", quote: "Travel limit: USD 100.",
    })), explanation: "The limits differ.", status: "open", found_at: date,
  }] }));
  await page.goto("/admin/insights");
  const question = page.getByText("What is the travel approval limit?", { exact: true });
  const status = page.getByText("Not covered", { exact: true });
  await expect(question).toBeVisible();
  expect((await question.boundingBox())!.y).toBeLessThan((await status.boundingBox())!.y);
  await page.getByRole("button", { name: "Conflicts", exact: true }).click();
  const scope = page.getByRole("definition").filter({ hasText: "Last 30 days" });
  await expect(scope).toBeVisible();
  await expect(page.getByText("Questions are shown without who asked them.", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: `Open ${filename}`, exact: true })).toHaveCount(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
});
