import { expect, test } from "@playwright/test";

import { mockApi } from "./fixtures";

for (const width of [360, 1440]) {
  test(`account actions and saved memories have separate destinations at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    await page.goto("/account");
    await expect(page.getByRole("link", { name: "Change password", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Appearance", exact: true })).toHaveCount(0);
    await expect(page.getByRole("region", { name: "Personal memory", exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Log out", exact: true })).toHaveCount(0);
    if (width < 1024) await page.getByRole("button", { name: "Open the menu", exact: true }).click();
    const trigger = page.getByRole("button", { name: "Account menu for Admin", exact: true });
    await trigger.click();
    const menu = page.getByRole("menu");
    await expect(menu.getByRole("menuitem", { name: "Change password", exact: true })).toHaveCount(0);
    await expect(menu.locator('[role^="menuitem"]')).toHaveText([
      "Account and usage", "Saved memories", "Light", "Dark", "System", "Log out",
    ]);
    await menu.getByRole("menuitemradio", { name: "Dark", exact: true }).click();
    await expect(page.locator("html")).toHaveClass(/dark/);
    await page.keyboard.press("Escape");
    await expect(menu).toBeHidden();
    await trigger.click();
    await menu.getByRole("menuitem", { name: "Saved memories", exact: true }).click();
    await expect(page).toHaveURL(/\/memories$/);
    await expect(page.getByRole("dialog", { name: "Menu", exact: true })).toBeHidden();
    await expect(page.getByRole("heading", { name: "Saved memories", exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "Change password", exact: true })).toHaveCount(0);
    await expect(page.getByRole("switch", { name: "Use and learn saved memories" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });

  test(`positive and negative feedback share filters and preserve space at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    await page.route("**/api/v1/insights/feedback?**", (route) => {
      const params = new URL(route.request().url()).searchParams;
      const rating = params.get("rating");
      return route.fulfill({ json: params.get("space_id") === "hr" ? [] : [{
        message_id: rating, question: rating === "up" ? "A helpful answer?" : "A missing answer?",
        answer: "The saved answer.", citations: [], reason: rating === "down" ? "incomplete" : null,
        comment: null, at: "2026-11-01T00:00:00Z", space_ids: ["finance"],
      }] });
    });
    await page.goto("/admin/insights?tab=rated&rating=up&space=finance");
    await expect(page.getByText("A helpful answer?", { exact: true })).toBeVisible();
    await page.getByText("Show the answer", { exact: true }).click();
    await expect(page.getByText("The saved answer.", { exact: true })).toBeVisible();
    const rating = page.getByRole("group", { name: "Rating", exact: true });
    await rating.getByRole("button", { name: "Rated down", exact: true }).click();
    await expect(page.getByText("A missing answer?", { exact: true })).toBeVisible();
    await expect(page).toHaveURL(/space=finance/);
    await page.getByRole("group", { name: "Space", exact: true }).getByRole("button", { name: "HR", exact: true }).click();
    await expect(page.getByText("No answers were rated down in the last 30 days.", { exact: true })).toBeVisible();
    await rating.getByRole("button", { name: "Rated up", exact: true }).click();
    await expect(page.getByText("No answers were rated up in the last 30 days.", { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });

  test(`reset password uses a labelled icon at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    await page.route("**/api/v1/users?**", (route) => route.fulfill({ json: { items: [{
      id: "person", name: "Person", email: "person@example.com", department: "hr", role: "user",
      is_active: true, must_change_password: false, created_at: "2026-11-01T00:00:00Z",
      daily_cost_limit_usd: null, usage_today: { cost_usd: 0, limit_usd: 1 }, usage_total: { cost_usd: 0, input_tokens: 0, output_tokens: 0 },
    }], total: 1 } }));
    await page.route("**/api/v1/users/person/reset-password", (route) => route.fulfill({ json: { temporary_password: "temporary-password" } }));
    await page.goto("/admin/users");
    const reset = page.getByRole("button", { name: "Reset password for Person", exact: true });
    await expect(reset).toHaveText("");
    await expect(reset.locator("svg")).toBeVisible();
    await reset.click();
    await page.getByRole("dialog", { name: "Reset Person's password?" }).getByRole("button", { name: "Reset password", exact: true }).click();
    const shown = page.getByRole("dialog", { name: "Temporary password" });
    await expect(shown).toContainText("It is shown only now");
    await expect(shown.getByRole("textbox")).toHaveValue("temporary-password");
  });
}
