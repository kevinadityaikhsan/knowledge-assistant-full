import { expect, test } from "@playwright/test";

import { mockApi } from "./fixtures";

const date = "2026-10-27T00:00:00Z";
const expired = { error: { code: "SESSION_EXPIRED", message: "Please log in again.", details: null } };

test("a temporary password goes straight to the password change", async ({ page }) => {
  const state = await mockApi(page);
  state.me = { ...state.me, user: { ...state.me.user, must_change_password: true } };
  await page.route("**/api/v1/auth/refresh", (route) => route.fulfill({ status: 401, json: expired }));
  await page.route("**/api/v1/auth/login", (route) => route.fulfill({ json: {
    access_token: "fixture", expires_in: 900, token_type: "bearer", user: state.me.user } }));
  const reads: string[] = [];
  page.on("request", (request) => { if (/\/api\/v1\/(spaces|documents|chatrooms)/.test(request.url())) reads.push(request.url()); });
  await page.goto("/login");
  await page.getByLabel("Email").fill("admin@example.com");
  await page.getByLabel("Password", { exact: true }).fill("temporary-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/change-password/);
  expect(reads).toEqual([]);
});

test("admin pages turn other accounts away without asking the API", async ({ page }) => {
  const state = await mockApi(page);
  state.me = { ...state.me, user: { ...state.me.user, role: "user" } };
  const reads: string[] = [];
  page.on("request", (request) => { if (/\/api\/v1\/(insights|users)/.test(request.url())) reads.push(request.url()); });
  for (const path of ["/admin/insights", "/admin/users"]) {
    await page.goto(path);
    await expect(page.getByText("This page is for admins.")).toBeVisible();
  }
  expect(reads).toEqual([]);
});

test("password resets ask first, refresh the account and never reset your own", async ({ page }) => {
  await mockApi(page);
  const account = (id: string, name: string) => ({ id, name, email: `${id}@example.com`, group_id: "default", role: "user",
    is_active: true, must_change_password: false, created_at: date,
    usage_today: { cost_usd: 0 }, usage_total: { cost_usd: 0, input_tokens: 0, output_tokens: 0 } });
  const accounts = [{ ...account("admin", "Admin"), role: "admin" }, account("member", "Member")];
  const resets: string[] = [];
  await page.route("**/api/v1/users?**", (route) => route.fulfill({ json: { items: accounts, total: accounts.length, page: 1, page_size: 100 } }));
  await page.route("**/api/v1/users/*/reset-password", (route) => {
    resets.push(route.request().url());
    accounts[1] = { ...accounts[1], must_change_password: true };
    return route.fulfill({ json: { temporary_password: "temporary-123" } });
  });
  await page.goto("/admin/users");
  const table = page.getByRole("table");
  await expect(table.getByRole("button", { name: "Reset password for Admin" })).toBeDisabled();
  await table.getByRole("button", { name: "Reset password for Member" }).click();
  expect(resets).toEqual([]);
  await page.getByRole("dialog").getByRole("button", { name: "Reset password" }).click();
  await expect(page.getByRole("textbox", { name: "Temporary password" })).toHaveValue("temporary-123");
  expect(resets).toHaveLength(1);
  await page.getByRole("button", { name: "Done" }).click();
  await expect(table.getByText("Temporary password", { exact: true })).toBeVisible();
});

test("logging out while another tab renews the session still logs out", async ({ page }) => {
  await mockApi(page);
  const logouts: string[] = [];
  await page.route("**/api/v1/auth/logout", (route) => {
    logouts.push(route.request().method());
    return route.fulfill({ status: 204 });
  });
  const waiting = () => page.evaluate(async () => (await navigator.locks.query()).pending?.length ?? 0);
  await page.goto("/chat");
  const account = page.getByRole("button", { name: "Account menu for Admin", exact: true });
  await expect(account).toBeVisible();
  // Another tab holds the session lock while it renews its session.
  await page.evaluate(() => new Promise<void>((held) => {
    void navigator.locks.request("knowledge-refresh", () => new Promise<void>((release) => {
      Object.assign(window, { releaseLock: release });
      held();
    }));
  }));
  await account.click();
  await page.getByRole("menuitem", { name: "Log out", exact: true }).click();
  await expect.poll(waiting).toBe(1);
  // A page whose token comes back expired asks to renew the session behind the logout.
  await page.route("**/api/v1/documents?**", (route) => route.fulfill({ status: 401, json: { error: {
    code: "TOKEN_EXPIRED", message: "The session token expired.", details: null } } }));
  await page.getByRole("link", { name: "Documents" }).first().click();
  await expect.poll(waiting).toBe(2);
  await page.evaluate(() => (window as unknown as { releaseLock: () => void }).releaseLock());
  await expect(page).toHaveURL(/\/login/);
  expect(logouts).toEqual(["POST"]);
});

test("pages may be framed only by this app", async ({ page }) => {
  await mockApi(page);
  const response = await page.goto("/login");
  expect(response?.headers()["content-security-policy"]).toContain("frame-ancestors 'self'");
});

test("a logout whose request fails leaves no session for a renewal queued behind it", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/auth/logout", (route) => route.abort());
  const waiting = () => page.evaluate(async () => (await navigator.locks.query()).pending?.length ?? 0);
  await page.goto("/chat");
  const account = page.getByRole("button", { name: "Account menu for Admin", exact: true });
  await expect(account).toBeVisible();
  await page.evaluate(() => new Promise<void>((held) => {
    void navigator.locks.request("knowledge-refresh", () => new Promise<void>((release) => {
      Object.assign(window, { releaseLock: release });
      held();
    }));
  }));
  await account.click();
  await page.getByRole("menuitem", { name: "Log out", exact: true }).click();
  await expect.poll(waiting).toBe(1);
  await page.route("**/api/v1/documents?**", (route) => route.fulfill({ status: 401, json: { error: {
    code: "TOKEN_EXPIRED", message: "The session token expired.", details: null } } }));
  await page.getByRole("link", { name: "Documents" }).first().click();
  await expect.poll(waiting).toBe(2);
  const renewals: string[] = [];
  page.on("request", (request) => { if (request.url().endsWith("/api/v1/auth/refresh")) renewals.push(request.method()); });
  await page.evaluate(() => (window as unknown as { releaseLock: () => void }).releaseLock());
  await expect(page).toHaveURL(/\/login/);
  await expect.poll(waiting).toBe(0);
  // The renewal queued behind the failed logout sends nothing, so the still-valid cookie revives no session.
  expect(renewals).toEqual([]);
});
