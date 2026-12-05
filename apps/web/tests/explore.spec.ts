import { expect, test } from "@playwright/test";

import { document as policy, mockApi } from "./fixtures";

const results = {
  documents: [{ id: policy.id, filename: policy.filename, summary: "Travel and expense rules.", space_id: "finance" }],
  topics: [{ id: "claim", name: "Expense claim", type: "form", aliases: [], space_id: "finance" }],
  facts: [{
    id: "fact", predicate: "has_limit", value: "USD 100", condition: null, statement: "A claim may be up to USD 100 a day.",
    quote: "up to USD 100 a day", document_id: policy.id, filename: policy.filename, page: 2,
    subject: { id: "claim", name: "Expense claim", type: "form" }, object: null, space_id: "finance",
  }],
};

test("Explore lists each space's documents and opens on a search box", async ({ page }) => {
  await mockApi(page);
  await page.goto("/explore");
  await expect(page.getByRole("searchbox", { name: "Search your documents" })).toBeFocused();
  // Only spaces with documents are shown, each with its documents and a way to its map.
  const finance = page.getByRole("region", { name: "Finance", exact: true });
  await expect(page.getByRole("region", { name: "Default", exact: true })).toHaveCount(0);
  await expect(finance.getByRole("link", { name: /Policy\.pdf/ })).toHaveAttribute("href", "/document/document");
  await expect(finance.getByRole("link", { name: /See how its documents connect/ })).toHaveAttribute("href", "/graph/finance?view=map");
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Explore" })).toHaveAttribute("aria-current", "page");
  // The map and the facts are one press away, on the first space with documents.
  const tabs = page.getByRole("navigation", { name: "Explore", exact: true });
  await expect(tabs.getByRole("link", { name: "Search", exact: true })).toHaveAttribute("aria-current", "page");
  await expect(tabs.getByRole("link", { name: "Map", exact: true })).toHaveAttribute("href", "/graph/finance?view=map");
  await expect(tabs.getByRole("link", { name: "Facts", exact: true })).toHaveAttribute("href", "/graph/finance?view=facts");
});

for (const width of [390, 1280]) {
  test(`a search shows what the documents say, where, and about what at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await mockApi(page);
    const asked: string[] = [];
    await page.route("**/api/v1/search?**", (route) => {
      asked.push(new URL(route.request().url()).searchParams.get("q")!);
      return route.fulfill({ json: results });
    });
    await page.goto("/explore");
    await page.getByRole("searchbox", { name: "Search your documents" }).fill("claim limit");
    await expect(page).toHaveURL(/\/explore\?q=claim\+limit$/);
    const said = page.getByRole("region", { name: "What the documents say" });
    await expect(said.getByText("A claim may be up to USD 100 a day.")).toBeVisible();
    await expect(said.getByRole("link", { name: "Expense claim" })).toHaveAttribute("href", "/graph/finance?entity=claim&view=map");
    await expect(page.getByRole("region", { name: "Topics" }).getByRole("link", { name: /Expense claim/ })).toBeVisible();
    await expect(page.getByRole("region", { name: "Documents" }).getByRole("link", { name: /Travel and expense rules/ })).toBeVisible();
    expect(asked).toEqual(["claim limit"]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}

test("a search that finds nothing offers to ask in chat", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/search?**", (route) => route.fulfill({ json: { documents: [], topics: [], facts: [] } }));
  await page.goto("/explore?q=parking");
  await expect(page.getByText(/Nothing in your documents matches “parking”/)).toBeVisible();
  await expect(page.getByRole("link", { name: "Ask in chat" })).toHaveAttribute("href", "/chat?q=parking");
});
