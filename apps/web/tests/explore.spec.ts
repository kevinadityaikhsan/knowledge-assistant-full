import { expect, test } from "@playwright/test";

import { document as policy, mockApi } from "./fixtures";

const results = {
  documents: [{ id: policy.id, filename: policy.filename, summary: "Travel and expense rules.", space_id: "finance" }],
  topics: [{ id: "claim", name: "Expense claim", type: "work", aliases: [], space_id: "finance" }],
  facts: [{
    id: "fact", force: "statement", action: "is limited to", value: "USD 100", constraints: [], based_on: null, statement: "A claim may be up to USD 100 a day.",
    quotes: [{ text: "up to USD 100 a day" }], titles: [], document_id: policy.id, filename: policy.filename, page: 2,
    subject: { id: "claim", name: "Expense claim", type: "work" }, object: null, space_id: "finance",
  }],
};

test("Explore lists each space's documents and opens on a search box", async ({ page }) => {
  await mockApi(page);
  await page.goto("/explore");
  await expect(page).toHaveURL(/\/explore\/search$/);
  await expect(page.getByRole("searchbox", { name: "Search your documents" })).toBeFocused();
  // Only spaces with documents are shown, each with its documents.
  const finance = page.getByRole("region", { name: "Finance", exact: true });
  await expect(page.getByRole("region", { name: "Default", exact: true })).toHaveCount(0);
  await expect(finance.getByRole("link", { name: /Policy\.pdf/ })).toHaveAttribute("href", "/document/document");
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Explore" })).toHaveAttribute("aria-current", "page");
});

for (const width of [390, 1280]) {
  test(`Explore's views keep their tabs in one place and open the first space with documents at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 560 });
    await mockApi(page);
    await page.goto("/explore/search");
    const tabs = page.getByRole("navigation", { name: "Explore", exact: true });
    await expect(tabs.getByRole("link", { name: "Search", exact: true })).toHaveAttribute("aria-current", "page");
    const place = await tabs.boundingBox();
    for (const view of ["Map", "Facts", "Search"]) {
      await tabs.getByRole("link", { name: view, exact: true }).click();
      await expect(tabs.getByRole("link", { name: view, exact: true })).toHaveAttribute("aria-current", "page");
      await expect(page).toHaveURL(new RegExp(`/explore/${view.toLowerCase()}`));
      expect(await tabs.boundingBox()).toEqual(place);
    }
    await page.goto("/explore/map");
    await expect(page.getByRole("combobox", { name: "Knowledge space" })).toHaveText(/Finance/);
    await expect(tabs.getByRole("link", { name: "Facts", exact: true })).toHaveAttribute("href", "/explore/facts?space=finance");
  });
}

for (const width of [390, 1280]) {
  test(`a search shows what the documents say, where, and about what at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await mockApi(page);
    const asked: string[] = [];
    await page.route("**/api/v1/search?**", (route) => {
      asked.push(new URL(route.request().url()).searchParams.get("q")!);
      return route.fulfill({ json: results });
    });
    await page.goto("/explore/search");
    await page.getByRole("searchbox", { name: "Search your documents" }).fill("claim limit");
    await expect(page).toHaveURL(/\/explore\/search\?q=claim\+limit$/);
    const said = page.getByRole("region", { name: "What the documents say" });
    await expect(said.getByText("A claim may be up to USD 100 a day.")).toBeVisible();
    await expect(said.getByRole("link", { name: "Expense claim" })).toHaveAttribute("href", "/explore/map?space=finance&entity=claim");
    await expect(page.getByRole("region", { name: "Topics" }).getByRole("link", { name: /Expense claim/ })).toBeVisible();
    await expect(page.getByRole("region", { name: "Documents" }).getByRole("link", { name: /Travel and expense rules/ })).toBeVisible();
    expect(asked).toEqual(["claim limit"]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}

test("a search that finds nothing offers to ask in chat", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/search?**", (route) => route.fulfill({ json: { documents: [], topics: [], facts: [] } }));
  await page.goto("/explore/search?q=parking");
  await expect(page.getByText(/Nothing in your documents matches “parking”/)).toBeVisible();
  await expect(page.getByRole("link", { name: "Ask in chat" })).toHaveAttribute("href", "/chat?q=parking");
});

test("the map opens again after the facts without an error", async ({ page }) => {
  await mockApi(page);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/explore/search");
  const tabs = page.getByRole("navigation", { name: "Explore", exact: true });
  // A page left behind stays mounted while hidden, so the map comes back rather than starting afresh.
  for (const view of ["Map", "Facts", "Map", "Search", "Map"]) {
    await tabs.getByRole("link", { name: view, exact: true }).click();
    await expect(tabs.getByRole("link", { name: view, exact: true })).toHaveAttribute("aria-current", "page");
    if (view === "Map") await expect(page.getByRole("application", { name: /Knowledge graph/ })).toBeVisible();
    await page.waitForTimeout(500);
  }
  expect(errors).toEqual([]);
});

test("a page that fails while showing offers to try again and keeps the sidebar", async ({ page }) => {
  await mockApi(page);
  // A list the page can't read makes it fail as it shows.
  await page.route("**/api/v1/spaces", (route) => route.fulfill({ json: { unexpected: true } }));
  await page.goto("/explore/search");
  await expect(page.getByRole("heading", { name: "This page ran into a problem." })).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again", exact: true })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
});
