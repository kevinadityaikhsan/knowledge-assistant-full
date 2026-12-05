import { expect, test } from "@playwright/test";

import { document as documentFixture, mockApi, mockRooms } from "./fixtures";

test("the facts use one toolbar and stay open when changing spaces", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/spaces", (route) => route.fulfill({ json: [
    { id: "finance", name: "Finance", description: "Finance", indexed_documents: 1 },
    { id: "hr", name: "HR", description: "HR", indexed_documents: 2 },
  ] }));
  const mapRequests: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.endsWith("/graph")) mapRequests.push(request.url());
  });
  await page.goto("/explore/facts?space=finance");
  const controls = page.getByRole("group", { name: "Knowledge graph controls", exact: true });
  await expect(controls.getByRole("searchbox", { name: "Search facts" })).toBeVisible();
  expect((await controls.boundingBox())!.height).toBeLessThanOrEqual(56);
  await expect(controls.getByRole("button", { name: "Connect", exact: true })).toHaveCount(0);
  await controls.getByRole("combobox", { name: "Knowledge space" }).click();
  await page.getByRole("option", { name: "HR 2 active documents", exact: true }).click();
  await expect(page).toHaveURL(/\/explore\/facts\?space=hr/);
  expect(mapRequests).toEqual([]);
});

test("document scope remains visible and applies to the selected graph view", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 844 });
  const state = await mockApi(page);
  const filename = "Long policy document filename ".repeat(8) + ".pdf";
  state.document = { ...documentFixture, filename };
  await page.goto("/explore/facts?space=finance");
  await page.getByRole("combobox", { name: "Document scope: All documents", exact: true }).click();
  const option = page.getByRole("option", { name: filename, exact: true });
  await expect(option).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  await option.click();
  await expect(page).toHaveURL(/\/explore\/facts\?space=finance&document=document$/);
  await expect(page.getByRole("combobox", { name: `Document scope: ${filename}`, exact: true })).toBeVisible();
});

test("an unavailable document scope list retries when reopened", async ({ page }) => {
  await mockApi(page);
  let unavailable = true;
  await page.route("**/api/v1/documents?**", (route) => route.fulfill(unavailable ? {
    status: 503, json: { error: { code: "UNAVAILABLE", message: "Try again.", details: null } },
  } : { json: { items: [documentFixture], total: 1, page: 1, page_size: 100 } }));
  await page.goto("/explore/facts?space=finance");
  const picker = page.getByRole("combobox", { name: "Document scope: All documents", exact: true });
  await picker.click();
  await expect(page.getByRole("option", { name: "List unavailable. Reopen to retry.", exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  unavailable = false;
  await picker.click();
  await expect(page.getByRole("option", { name: "Policy.pdf", exact: true })).toBeVisible();
});

for (const width of [360, 768, 1440]) {
  test(`a selected document is removed with its own cross at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    await page.goto("/explore/map?space=finance&document=document&depth=2");
    const cross = page.getByRole("button", { name: "Show every document instead of Policy.pdf", exact: true });
    const scope = page.getByRole("combobox", { name: "Document scope: Policy.pdf", exact: true });
    const [inner, outer] = await Promise.all([cross, scope].map((element) => element.boundingBox()));
    expect(inner!.x).toBeGreaterThan(outer!.x);
    expect(inner!.x + inner!.width).toBeLessThanOrEqual(outer!.x + outer!.width);
    await cross.click();
    await expect(page).toHaveURL(/\/explore\/map\?space=finance&depth=2$/);
    await expect(cross).toHaveCount(0);
    await expect(page.getByRole("combobox", { name: "Document scope: All documents", exact: true })).toBeVisible();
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
      const date = row.locator('dd[title="Ready 3 weeks ago"]');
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
  await expect(page.locator("dt").getByText("Ready", { exact: true })).toHaveCount(0);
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
    const picker = page.getByRole("button", { name: /^Look in/ });
    await expect(picker).toBeVisible();
    const bounds = await picker.evaluate((element) => {
      const box = element.getBoundingClientRect();
      const form = element.closest("form")!.getBoundingClientRect();
      return { left: box.left >= form.left, right: box.right <= form.right };
    });
    expect(bounds).toEqual({ left: true, right: true });
    const send = page.getByRole("button", { name: "Send question", exact: true });
    const [left, right] = await Promise.all([picker, send].map((element) => element.boundingBox()));
    expect(left!.x + left!.width).toBeLessThan(right!.x);
    await question.fill("Find the policy");
    await expect(send).toBeEnabled();
    await picker.click();
    await expect(page.getByRole("heading", { name: /^Only from these documents/ })).toBeVisible();
    await page.getByRole("checkbox", { name: "Policy.pdf", exact: true }).check();
    await expect(page.getByRole("button", { name: "Look in: Policy.pdf", exact: true })).toBeVisible();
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
        id: "room", title: "Travel policy review", section_id: null, space_ids: ["finance"], documents: [],
        usage: { cost_usd: 0, input_tokens: 0, output_tokens: 0 },
        created_at: date, updated_at: date, last_message_at: null,
      };
      await mockRooms(page, [chatroom]);
      await page.route("**/api/v1/chatrooms/room/messages?**", (route) => route.fulfill({ json: { items: [], has_more: false } }));
      await page.goto("/chat/room");
      const picker = page.getByRole("button", { name: /^Look in/ });
      await expect(picker).toBeVisible();
      await expect(picker).toHaveCount(1);
      expect(await picker.evaluate((element) => Boolean(element.closest("form")))).toBe(true);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
      await picker.click();
      await expect(page.getByRole("heading", { name: /^Only from these documents/ })).toBeVisible();
    });
  }
});
