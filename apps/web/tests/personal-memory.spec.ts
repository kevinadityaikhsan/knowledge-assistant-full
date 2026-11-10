import { expect, test } from "@playwright/test";

import { mockApi } from "./fixtures";

test("a shrinking memory list keeps a route back from an empty later page", async ({ page }) => {
  await mockApi(page);
  let shrunk = false;
  await page.route("**/api/v1/me/memories?**", (route) => {
    const current = Number(new URL(route.request().url()).searchParams.get("page"));
    if (current === 2) shrunk = true;
    return route.fulfill({ json: {
      items: current === 1 ? [{ id: "kept", text: "Retained preference", created_at: null, updated_at: null }] : [],
      total: shrunk ? 1 : 11, enabled: true, limit: 100,
    } });
  });
  await page.goto("/account");
  const section = page.locator("section").filter({ has: page.getByRole("heading", { name: "Saved memories", exact: true }) });
  await section.getByRole("button", { name: "Next", exact: true }).click();
  await expect(section.getByText("No memories on this page.", { exact: false })).toBeVisible();
  await section.getByRole("button", { name: "Previous", exact: true }).click();
  await expect(section.getByText("Retained preference", { exact: true })).toBeVisible();
});

test("saved memories support editing, forgetting and disabling without hiding records", async ({ page }) => {
  await mockApi(page);
  let enabled = true;
  let records = [{ id: "memory", text: "Prefer concise Indonesian answers.", created_at: null, updated_at: null }];
  await page.route("**/api/v1/me/memories**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname.endsWith("/settings")) enabled = request.postDataJSON().enabled;
    else if (request.method() === "PATCH") records[0].text = request.postDataJSON().text;
    else if (request.method() === "DELETE") {
      records = [];
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ json: { items: records, total: records.length, enabled, limit: 100 } });
  });
  await page.goto("/account");
  const section = page.locator("section").filter({ has: page.getByRole("heading", { name: "Saved memories", exact: true }) });
  await expect(section.getByText("Prefer concise Indonesian answers.", { exact: true })).toBeVisible();
  const enabledColor = await section.getByRole("switch").evaluate((element) => getComputedStyle(element).backgroundColor);
  await section.getByRole("switch").click();
  await expect(section.getByText("Personal memory is off.", { exact: false })).toBeVisible();
  await expect.poll(() => section.getByRole("switch").evaluate((element) => getComputedStyle(element).backgroundColor)).not.toBe(enabledColor);
  await expect(section.getByRole("button", { name: "Add", exact: true })).toBeDisabled();
  await section.getByRole("button", { name: "Edit memory: Prefer concise Indonesian answers." }).click();
  await page.getByRole("textbox", { name: "Memory", exact: true }).fill("Prefer detailed Indonesian answers.");
  await page.getByRole("button", { name: "Save memory", exact: true }).click();
  await expect(section.getByText("Prefer detailed Indonesian answers.", { exact: true })).toBeVisible();
  await section.getByRole("button", { name: "Forget memory: Prefer detailed Indonesian answers." }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Forget", exact: true }).click();
  await expect(section.getByText("No saved memories.", { exact: false })).toBeVisible();
});

test("chat deletion retains memories by default and offers source-memory removal", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/chatrooms", (route) => route.fulfill({ json: { items: [{
    id: "room", title: "Memory test", space_ids: ["finance"], documents: [],
    usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0 },
    created_at: "2026-11-01T00:00:00Z", updated_at: "2026-11-01T00:00:00Z", last_message_at: null,
  }], max_chatrooms: 5 } }));
  let removed = "";
  await page.route("**/api/v1/chatrooms/room?**", (route) => {
    removed = route.request().url();
    return route.fulfill({ status: 204 });
  });
  await page.goto("/chat");
  await page.getByRole("button", { name: "Delete Memory test", exact: true }).click();
  const checkbox = page.getByRole("checkbox", { name: "Also forget saved memories learned in this chat" });
  await expect(checkbox).not.toBeChecked();
  await checkbox.check();
  await page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }).click();
  await expect.poll(() => removed).toContain("forget_memories=true");
});
