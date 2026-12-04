import { expect, test } from "@playwright/test";

import { mockApi } from "./fixtures";

const unavailable = { error: { code: "UNAVAILABLE", message: "Temporarily unavailable.", details: null } };

for (const width of [360, 1024]) {
  test(`one space control filters the overview and resets at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    await page.route("**/api/v1/spaces", (route) => route.fulfill({ json: [
      { id: "finance", name: "Finance", indexed_documents: 4 },
      { id: "hr", name: "HR", indexed_documents: 3 },
      { id: "marketing", name: "Marketing", indexed_documents: 2 },
    ] }));
    await page.goto("/documents");
    const spaces = page.getByRole("region", { name: "Knowledge spaces", exact: true });
    const all = spaces.getByRole("button", { name: "All spaces 9", exact: true });
    await expect(all).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("group", { name: "Space", exact: true })).toHaveCount(0);
    const finance = spaces.getByRole("button", { name: "Finance 4", exact: true });
    await Promise.all([
      page.waitForRequest((request) => new URL(request.url()).searchParams.get("space_id") === "finance"),
      finance.click(),
    ]);
    await expect(finance).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("link", { name: "All documents", exact: true })).toHaveAttribute("href", "/documents/all?space=finance");
    await all.click();
    await expect(all).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("link", { name: "All documents", exact: true })).toHaveAttribute("href", "/documents/all");
  });
}

test("space catalog failures can be retried before filtering", async ({ page }) => {
  await mockApi(page);
  let failed = true;
  await page.route("**/api/v1/spaces", (route) => failed ? route.fulfill({ status: 503, json: unavailable }) : route.fallback());
  await page.goto("/documents");
  const spaces = page.getByRole("region", { name: "Knowledge spaces", exact: true });
  await expect(spaces.getByRole("alert")).toBeVisible();
  await expect(spaces.getByRole("button", { name: /^All spaces/ })).toBeVisible();
  await expect(spaces.getByRole("button", { name: /^Finance/ })).toHaveCount(0);
  failed = false;
  await spaces.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(spaces.getByRole("button", { name: "All spaces 1", exact: true })).toBeVisible();
});

test("a document scope excludes another document's spotlight and restores it on return", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/spaces/finance/overview", (route) => route.fulfill({ json: {
    language: "en", documents: [
      { id: "document", filename: "Policy.pdf", facts: 40, entities: 40 },
      { id: "other", filename: "Other.pdf", facts: 1, entities: 1 },
    ], facts: 41, entities: 41, shared: [], questions: [],
    fact: { id: "fact", document_id: "other", filename: "Other.pdf", page: 1,
      subject: { id: "entity", name: "Travel policy", type: "concept" }, object: null,
      predicate: "has_limit", statement: "The allowance is USD 100.", quote: "USD 100" },
  } }));
  await page.goto("/graph/finance?view=map&document=document");
  await expect(page.getByRole("button", { name: "Show every document instead of Policy.pdf", exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Did you know?", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Show every document instead of Policy.pdf", exact: true }).click();
  await expect(page.getByRole("region", { name: "Did you know?", exact: true })).toContainText("The allowance is USD 100.");
});

test("graph overview can retry independently of the working map", async ({ page }) => {
  await mockApi(page);
  let failed = true;
  await page.route("**/api/v1/spaces/finance/overview", (route) => failed ? route.fulfill({ status: 503, json: unavailable }) : route.fallback());
  await page.goto("/graph/finance?view=map");
  await expect(page.getByRole("button", { name: "Zoom in", exact: true })).toBeVisible();
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toContainText("Temporarily unavailable");
  failed = false;
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(page.getByRole("button", { name: "Policy.pdf 40 facts", exact: true })).toBeVisible();
});

test("Insights validates its tab, retries reads and retains cached questions after failed refresh", async ({ page }) => {
  await mockApi(page);
  let failed = true;
  await page.route("**/api/v1/insights/gaps?**", (route) => failed
    ? route.fulfill({ status: 503, json: unavailable })
    : route.fulfill({ json: [{ kind: "none", question: "What is the travel limit?", missing: "The limit.",
      space_ids: ["finance"], count: 1, last_at: "2026-10-27T00:00:00Z" }] }));
  await page.goto("/admin/insights?tab=unknown&space=unknown");
  await expect(page.getByRole("group", { name: "Space", exact: true }).getByRole("button", { name: "All spaces", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toContainText("Temporarily unavailable");
  await expect(page.getByText("No knowledge gaps were recorded in the last 30 days.", { exact: true })).toHaveCount(0);
  failed = false;
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  const question = page.getByText("What is the travel limit?", { exact: true });
  await expect(question).toBeVisible();
  await page.clock.install();
  await page.clock.fastForward(11_000);
  failed = true;
  const refresh = page.waitForResponse((response) => response.url().includes("/insights/gaps?") && response.status() === 503);
  await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
  await refresh;
  await page.clock.runFor(2000);
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toBeVisible();
  await expect(question).toBeVisible();
  failed = false;
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toHaveCount(0);
});
