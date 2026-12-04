import { expect, test } from "@playwright/test";

import { document as documentFixture, mockApi } from "./fixtures";

for (const status of [429, 503]) {
  test(`a document popup can retry after a ${status} response`, async ({ page }) => {
    await mockApi(page);
    let unavailable = true;
    await page.route("**/api/v1/documents/document", (route) => route.fulfill(unavailable ? {
      status, json: { error: { code: status === 429 ? "RATE_LIMITED" : "UNAVAILABLE",
        message: "Document details are temporarily unavailable.", details: null } },
    } : { json: documentFixture }));
    await page.goto("/documents");
    await page.getByRole("button", { name: "Policy.pdf", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("alert")).toContainText("temporarily unavailable");
    await expect(dialog.getByRole("heading", { name: "Document unavailable", exact: true })).toBeVisible();
    unavailable = false;
    await dialog.getByRole("button", { name: "Try again", exact: true }).click();
    await expect(dialog.getByRole("region", { name: "Summary", exact: true })).toBeVisible();
    await expect(dialog.getByRole("alert")).toHaveCount(0);
  });
}

for (const theme of ["light", "dark"]) {
  test(`document details have labelled metadata and a full-width summary in ${theme} mode`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
    const state = await mockApi(page);
    state.document = { ...documentFixture, page_count: 100, summary: "A policy summary. ".repeat(35),
      usage: { cost_usd: 0.04, input_tokens: 16245, output_tokens: 15798 } };
    await page.goto("/document/document");
    const summary = page.getByRole("region", { name: "Summary", exact: true });
    await expect(summary).toBeVisible();
    const widths = await summary.evaluate((section) => ({
      section: section.getBoundingClientRect().width,
      text: section.querySelector("p")!.getBoundingClientRect().width,
    }));
    expect(widths.section - widths.text).toBeLessThan(40);
    await page.goto("/documents");
    await page.getByRole("region", { name: "Active", exact: true }).getByRole("button", { name: "Policy.pdf", exact: true }).click();
    const dialog = page.getByRole("dialog");
    for (const label of ["Format", "Length", "Size", "Uploaded", "Reviewed", "Indexed"]) {
      await expect(dialog.locator("dt").getByText(label, { exact: true })).toBeVisible();
    }
    for (const name of ["Knowledge graph", "LLM usage in total"]) {
      await expect(dialog.getByRole("heading", { name, exact: true })).toBeVisible();
    }
    await page.setViewportSize({ width: 360, height: 800 });
    await expect(dialog.getByRole("region", { name: "Summary" })).toBeVisible();
    expect((await dialog.getByText("100 pages", { exact: true }).boundingBox())!.height).toBeLessThan(30);
    expect(await dialog.evaluate((element) => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    const close = dialog.getByRole("button", { name: "Close", exact: true });
    await dialog.evaluate(async (element) => {
      await Promise.all(element.getAnimations().map((animation) => animation.finished));
    });
    const before = await close.evaluate((element) => element.getBoundingClientRect().y - element.closest('[role="dialog"]')!.getBoundingClientRect().y);
    await dialog.locator('[data-slot="document-dialog-body"]').evaluate((element) => { element.scrollTop = element.scrollHeight; });
    await expect(dialog.getByRole("button", { name: "Delete document", exact: true })).toBeInViewport();
    await expect(close).toBeInViewport();
    const after = await close.evaluate((element) => element.getBoundingClientRect().y - element.closest('[role="dialog"]')!.getBoundingClientRect().y);
    expect(after).toBeCloseTo(before, 0);
  });
}

test("mixed document states align and active documents have one state control", async ({ page }) => {
  await mockApi(page);
  const documents = (["indexed", "inactive", "rejected", "replaced", "pending_review", "failed"] as const).map((status) => ({
    ...documentFixture, id: status, filename: `${status}.pdf`, status,
  }));
  await page.route("**/api/v1/documents?**", (route) => route.fulfill({
    json: { items: documents, page: 1, page_size: 20, total: documents.length },
  }));
  await page.goto("/documents/all");
  const list = page.getByRole("region", { name: "All documents", exact: true });
  const rows = list.getByRole("listitem");
  await expect(rows).toHaveCount(6);
  await expect(rows.nth(0).getByRole("switch")).toBeChecked();
  await expect(rows.nth(0).getByText("Active", { exact: true })).toHaveCount(1);
  await expect(rows.nth(1).getByRole("switch")).not.toBeChecked();
  const positions = await rows.evaluateAll((items) => items.map((item) => {
    return {
      state: item.querySelector('[data-slot="document-state"]')!.getBoundingClientRect().x,
      actions: item.querySelector('[data-slot="document-actions"]')!.getBoundingClientRect().x,
    };
  }));
  expect(new Set(positions.map((position) => position.state)).size).toBe(1);
  expect(new Set(positions.map((position) => position.actions)).size).toBe(1);
  await page.setViewportSize({ width: 360, height: 800 });
  await expect(rows.nth(0).getByRole("button", { name: "indexed.pdf", exact: true })).toBeVisible();
  expect(await rows.evaluateAll((items) => items.every((item) => item.scrollWidth <= item.clientWidth + 1))).toBe(true);
});

for (const kind of ["roles", "rules"]) {
  test(`${kind} column headers remain visible when their rows scroll`, async ({ page }) => {
    await mockApi(page);
    const facts = Array.from({ length: 45 }, (_, i) => ({
      id: `fact-${i}`, predicate: kind === "roles" ? "approves" : "has_limit", value: "USD 100", condition: null,
      statement: "Claims have a limit of USD 100.", quote: "Claims have a limit of USD 100.",
      document_id: "document", filename: "Policy.pdf", page: 1,
      subject: { id: `role-${i}`, name: `Role ${String(i).padStart(2, "0")}`, type: "role" }, object: null,
    }));
    await page.route("**/api/v1/spaces/finance/facts?**", (route) => route.fulfill({ json: facts }));
    await page.goto(`/graph/finance?view=${kind}`);
    const heading = page.getByRole("columnheader", { name: kind === "roles" ? "Role" : "About", exact: true });
    await expect(heading).toBeVisible();
    const before = await heading.boundingBox();
    await heading.evaluate((element) => {
      let parent = element.parentElement;
      while (parent && getComputedStyle(parent).overflowY !== "auto") parent = parent.parentElement;
      parent!.scrollTop = 450;
    });
    await expect.poll(async () => (await heading.boundingBox())!.y).toBeCloseTo(before!.y, 0);
    expect(await heading.evaluate((element) => parseFloat(getComputedStyle(element).fontSize))).toBeGreaterThanOrEqual(14);
  });
}

test("the roles table shows only the relations its facts state", async ({ page }) => {
  await mockApi(page);
  const facts = ["Report injuries under RIDDOR.", "Keep the accident book."].map((statement, i) => ({
    id: `fact-${i}`, predicate: "responsible_for", value: null, condition: null, statement, quote: statement,
    document_id: "document", filename: "Guide.pdf", page: 1,
    subject: { id: "employer", name: "Employer", type: "role" }, object: null,
  }));
  await page.route("**/api/v1/spaces/finance/facts?**", (route) => route.fulfill({ json: facts }));
  await page.goto("/graph/finance?view=roles");
  await expect(page.getByRole("columnheader", { name: "Responsible for", exact: true })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "Approves", exact: true })).toHaveCount(0);
});

for (const width of [360, 768, 1024, 1440]) {
  test(`users have one page scroll at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await mockApi(page);
    const users = Array.from({ length: 35 }, (_, i) => ({
      id: `user-${i}`, name: i === 34 ? "UnbrokenName".repeat(8) : `User ${i}`,
      email: i === 34 ? `${"a".repeat(60)}@example.com` : `user-${i}@example.com`, group_id: "default", role: "user",
      is_active: true, must_change_password: false, created_at: "2026-10-27T00:00:00Z",
      daily_cost_limit_usd: null, usage_today: { cost_usd: 0, limit_usd: 1 }, usage_total: { cost_usd: 0, input_tokens: 0, output_tokens: 0 },
    }));
    await page.route("**/api/v1/users?**", (route) => route.fulfill({ json: { items: users, total: users.length } }));
    await page.goto("/admin/users");
    await expect(page.getByRole("heading", { name: "Users", exact: true })).toBeVisible();
    await expect(page.getByText("user-0@example.com", { exact: true }).filter({ visible: true })).toBeVisible();
    await page.evaluate(() => window.scrollTo(0, 500));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
    const nested = await page.locator("main").evaluate((main) => [...main.querySelectorAll("*")].filter((element) =>
      ["auto", "scroll"].includes(getComputedStyle(element).overflowY) && element.scrollHeight > element.clientHeight + 1).length);
    expect(nested).toBe(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    if (width >= 1024) {
      const heading = page.getByRole("columnheader", { name: "User", exact: true });
      await expect.poll(async () => (await heading.boundingBox())!.y).toBeCloseTo(0, 0);
      await expect(page.getByRole("cell", { name: "User 0 user-0@example.com" })).not.toBeInViewport();
    }
    if (width < 1024) await page.getByRole("button", { name: "Open the menu", exact: true }).click();
    await expect(page.getByRole("navigation", { name: "Main", exact: true })).toBeInViewport();
    await page.getByRole("link", { name: "New chat", exact: true }).click();
    await expect(page.getByRole("textbox", { name: "Your question", exact: true })).toBeInViewport();
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
  });
}
