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

for (const width of [360, 1280]) {
  test(`the language for suggested questions saves when chosen and the questions follow it at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    const state = await mockApi(page);
    state.document = { ...state.document, questions: [{ en: "Who approves leave?", id: "Siapa yang menyetujui cuti?", entities: [] }] };
    const sent: unknown[] = [];
    page.on("request", (request) => {
      if (request.method() === "PATCH" && request.url().endsWith("/api/v1/me")) sent.push(request.postDataJSON());
    });
    await page.goto("/account");
    const choice = page.getByRole("group", { name: "Language for suggested questions", exact: true });
    await expect(choice.getByRole("button", { name: "Automatic", exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByText("Suggested questions come in the language of your latest answer.", { exact: true })).toBeVisible();
    await choice.getByRole("button", { name: "Bahasa Indonesia", exact: true }).click();
    await expect(choice.getByRole("button", { name: "Bahasa Indonesia", exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByText("Suggested questions come in Indonesian.", { exact: true })).toBeVisible();
    expect(sent).toEqual([{ suggestion_language: "id" }]);
    // The three choices fit the narrowest phone without a sideways scroll.
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await page.goto("/document/document");
    await expect(page.getByRole("link", { name: /Siapa yang menyetujui cuti\?/ })).toBeVisible();
    await expect(page.getByText("Who approves leave?")).toHaveCount(0);
  });
}

test("a language that couldn't be saved goes back to the one saved, and says why", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/me", (route) => route.request().method() === "PATCH"
    ? route.fulfill({ status: 503, json: { error: { code: "UNAVAILABLE", message: "Temporarily unavailable.", details: null } } })
    : route.fallback());
  await page.goto("/account");
  const choice = page.getByRole("group", { name: "Language for suggested questions", exact: true });
  await choice.getByRole("button", { name: "English", exact: true }).click();
  await expect(page.getByText("Temporarily unavailable.")).toBeVisible();
  await expect(choice.getByRole("button", { name: "Automatic", exact: true })).toHaveAttribute("aria-pressed", "true");
});
