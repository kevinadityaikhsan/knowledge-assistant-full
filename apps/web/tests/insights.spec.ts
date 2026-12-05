import { expect, test } from "@playwright/test";

import { mockApi } from "./fixtures";

const date = "2026-11-27T00:00:00Z";
const unavailable = { error: { code: "UNAVAILABLE", message: "Temporarily unavailable.", details: null } };
const gap = { missing: "Travel limit for 2027", questions: ["What is the travel limit?", "How much may I claim in 2027?"],
  count: 3, people: 2, space_ids: ["finance"], last_at: date, message_ids: ["a".repeat(24), "b".repeat(24)] };

for (const width of [360, 1280]) {
  test(`insights show usage, what to improve and the documents used at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 560 });
    await mockApi(page);
    await page.route("**/api/v1/insights/gaps?**", (route) => route.fulfill({ json: [gap] }));
    const filename = "A very long policy document filename ".repeat(8) + ".pdf";
    await page.route("**/api/v1/insights/conflicts?**", (route) => route.fulfill({ json: [{
      id: "conflict", space_id: "finance", entity: { id: "entity", name: "Travel" }, predicate: "has_limit",
      statements: ["a", "b"].map((id) => ({ document_id: id, filename, page: 1, statement: "The travel limit is USD 100.", quote: "USD 100" })),
      explanation: "The limits differ.", status: "open", found_at: date,
    }] }));
    await page.goto("/admin/insights");
    const usage = page.getByRole("region", { name: "Usage", exact: true });
    await expect(usage.getByText("12", { exact: true })).toBeVisible();
    await expect(usage.getByText("75%", { exact: true })).toBeVisible();
    const todo = page.getByRole("region", { name: "To improve answers", exact: true });
    await todo.getByRole("region", { name: "Documents that may disagree" }).getByText("Travel", { exact: true }).click();
    await expect(todo.getByText("The travel limit is USD 100.")).toHaveCount(2);
    await todo.getByText(gap.missing, { exact: true }).click();
    await expect(todo.getByText("3 questions", { exact: true })).toBeVisible();
    await expect(todo.getByText("Asked by 2 people", { exact: true })).toBeVisible();
    await expect(todo.getByText("“How much may I claim in 2027?”", { exact: true })).toBeVisible();
    await expect(page.getByRole("region", { name: "Documents behind the answers" }).getByRole("link", { name: "Policy.pdf" })).toHaveAttribute("href", "/document/document");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}

test("a gap marked as done leaves the list, and undo brings it back", async ({ page }) => {
  await mockApi(page);
  let done = false;
  const sent: unknown[] = [];
  await page.route("**/api/v1/insights/gaps?**", (route) => route.fulfill({
    json: new URL(route.request().url()).searchParams.get("done") === String(done) ? [gap] : [],
  }));
  await page.route("**/api/v1/insights/reviewed", (route) => {
    const body = route.request().postDataJSON();
    sent.push(body);
    done = body.done;
    return route.fulfill({ status: 204 });
  });
  await page.goto("/admin/insights");
  const item = page.getByText(gap.missing, { exact: true });
  await item.click();
  await page.getByRole("button", { name: "Mark as done", exact: true }).click();
  await expect(item).toHaveCount(0);
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(item).toBeVisible();
  expect(sent).toEqual([true, false].map((value) => ({ message_ids: gap.message_ids, done: value })));
  done = true;
  await page.getByRole("button", { name: "Done", exact: true }).click();
  await expect(page).toHaveURL(/list=done/);
  await expect(item).toBeVisible();
});

test("the period and the space apply to every part of the page", async ({ page }) => {
  await mockApi(page);
  const asked: string[] = [];
  page.on("request", (request) => { if (request.url().includes("/insights/")) asked.push(request.url().split("/insights/")[1]); });
  await page.goto("/admin/insights?space=finance&days=7");
  await expect(page.getByText(/^Nothing needs your attention/)).toBeVisible();
  for (const part of ["usage", "gaps", "feedback", "conflicts"]) expect(asked.find((url) => url.startsWith(part))).toContain("space_id=finance");
  for (const part of ["usage", "gaps", "feedback"]) expect(asked.find((url) => url.startsWith(part))).toContain("days=7");
  asked.length = 0;
  await page.getByRole("button", { name: "Helpful answers", exact: true }).click();
  await expect(page.getByText("No answer was rated helpful in this period.", { exact: true })).toBeVisible();
  expect(asked).toEqual([expect.stringContaining("rating=up")]);
});

test("a failed read can be retried and is not shown as nothing to do", async ({ page }) => {
  await mockApi(page);
  let failed = true;
  await page.route("**/api/v1/insights/gaps?**", (route) => failed ? route.fulfill({ status: 503, json: unavailable }) : route.fulfill({ json: [gap] }));
  await page.goto("/admin/insights?days=unknown&space=unknown");
  await expect(page.getByRole("button", { name: "30 days", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("alert").filter({ hasText: "This information couldn't be loaded." })).toContainText("Temporarily unavailable");
  await expect(page.getByText(/^Nothing needs your attention/)).toHaveCount(0);
  failed = false;
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(page.getByText(gap.missing, { exact: true })).toBeVisible();
});
