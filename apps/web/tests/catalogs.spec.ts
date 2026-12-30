import { expect, test } from "@playwright/test";

import { mockApi } from "./fixtures";

test("Explore stays marked in the sidebar on a space's map, and an empty map links to spaces with documents", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/v1/spaces/default/graph*", (route) => route.fulfill({ json: { nodes: [], edges: [], documents: [], related_documents: [] } }));
  await page.goto("/explore/map?space=default");
  const navigation = page.getByRole("navigation", { name: "Main", exact: true }).first();
  await expect(navigation.getByRole("link", { name: "Explore" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByLabel("Spaces with documents").getByRole("link", { name: "Finance (1)" })).toHaveAttribute("href", "/explore/map?space=finance");
  await page.getByRole("combobox", { name: "Knowledge space" }).click();
  await expect(page.getByRole("option", { name: "Finance 1 active documents" })).toBeVisible();
  // A space without documents leads nowhere, so only the one already open shows it.
  await expect(page.getByRole("option")).toHaveText(["Default0", "Finance1"]);
  await page.getByRole("option", { name: "Finance 1 active documents" }).click();
  await expect(page).toHaveURL(/\/explore\/map\?space=finance$/);
});

test("admins create independent spaces and groups and edit names without changing IDs", async ({ page }) => {
  await mockApi(page);
  const entries = {
    spaces: [{ id: "default", name: "Default", description: "Documents", indexed_documents: 0 }],
    groups: [{ id: "default", name: "Default", description: "Users" }],
  };
  await page.route(/\/api\/v1\/(spaces|groups)(?:\/[^/?]+)?$/, async (route) => {
    const path = new URL(route.request().url()).pathname.split("/");
    const kind = path[3] as keyof typeof entries;
    if (route.request().method() === "GET") return route.fulfill({ json: entries[kind] });
    const body = route.request().postDataJSON();
    if (route.request().method() === "POST") {
      const entry = { id: `custom-${kind}`, ...body };
      entries[kind].push(entry);
      return route.fulfill({ status: 201, json: entry });
    }
    const entry = entries[kind].find(({ id }) => id === path[4]);
    Object.assign(entry!, body);
    return route.fulfill({ json: entry });
  });
  await page.goto("/admin/settings");
  await expect(page.getByRole("heading", { name: "Spaces and groups" })).toBeVisible();
  for (const kind of ["space", "group"]) {
    await page.getByRole("button", { name: `New ${kind}`, exact: true }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Name", { exact: true }).fill(kind === "space" ? "School operations" : "Operations");
    await dialog.getByLabel("Description").fill(`A ${kind} description`);
    await dialog.getByRole("button", { name: "Save", exact: true }).click();
    await expect(dialog).not.toBeVisible();
  }
  await expect(page.getByText("School operations", { exact: true })).toBeVisible();
  await expect(page.getByText("Operations", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Edit Operations group", exact: true }).click();
  await page.getByRole("dialog").getByLabel("Name", { exact: true }).fill("Support");
  await page.getByRole("dialog").getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Support", { exact: true })).toBeVisible();
  expect(entries.groups[1].id).toBe("custom-groups");
  expect(entries.spaces[1].name).toBe("School operations");
});

test("a new chat looks in every space that has documents", async ({ page }) => {
  const state = await mockApi(page);
  state.me = { ...state.me, user: { ...state.me.user, group_id: "operations" } };
  await page.goto("/chat");
  let asked: unknown;
  await page.route("**/api/v1/chatrooms", (route) => { asked = route.request().postDataJSON(); return route.abort(); });
  await page.getByRole("button", { name: /^Look in/ }).click();
  const spaces = page.getByRole("group", { name: "Spaces to search", exact: true });
  await expect(spaces.getByRole("checkbox")).toHaveCount(1);
  await expect(spaces.getByRole("checkbox", { name: /^Finance/ })).toBeChecked();
  await page.keyboard.press("Escape");
  await page.getByRole("textbox", { name: "Your question" }).fill("What is the allowance?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect.poll(() => asked).toEqual({ space_ids: ["finance"] });
});

test("custom space names stay within the phone layout", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 900 });
  await mockApi(page);
  const longName = "A".repeat(80);
  await page.route("**/api/v1/spaces", (route) => route.fulfill({ json: [
    { id: "default", name: "Default", description: "Documents", indexed_documents: 0 },
    { id: "finance", name: longName, description: "Custom space", indexed_documents: 1 },
  ] }));
  for (const path of ["/documents", "/chat", "/admin/insights", "/explore/map?space=default"]) {
    await page.goto(path);
    await expect(page.getByRole("button", { name: "Open the menu" })).toBeVisible();
    if (path.startsWith("/explore")) {
      await page.getByRole("combobox", { name: "Knowledge space" }).click();
      await expect(page.getByRole("option", { name: longName })).toBeVisible();
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  }
});

test("empty spaces are left out of the space choices on documents and insights", async ({ page }) => {
  await mockApi(page);
  await page.goto("/documents");
  const spaces = page.getByRole("region", { name: "Knowledge spaces", exact: true });
  await expect(spaces.getByRole("button")).toHaveText(["All spaces1", "Finance1"]);
  await page.goto("/documents/active");
  await page.getByRole("combobox", { name: "Space", exact: true }).click();
  await expect(page.getByRole("option")).toHaveText(["All spaces", "Finance"]);
  await page.keyboard.press("Escape");
  await page.goto("/admin/insights");
  await page.getByRole("combobox", { name: "Space", exact: true }).click();
  await expect(page.getByRole("option")).toHaveText(["All spaces", "Finance"]);
});

test("an admin sees a space's kinds and joins one to another by renaming it", async ({ page }) => {
  await mockApi(page);
  let kinds = [
    { kind: "Hazard", entities: 2, examples: ["Falls from height", "Fire"] },
    { kind: "Risk", entities: 1, examples: ["Slips"] },
  ];
  const renamed: unknown[] = [];
  await page.route("**/api/v1/spaces/finance/kinds", async (route) => {
    if (route.request().method() === "PUT") {
      renamed.push(route.request().postDataJSON());
      kinds = [{ kind: "Hazard", entities: 3, examples: ["Falls from height", "Fire", "Slips"] }];
    }
    return route.fulfill({ json: kinds });
  });
  await page.goto("/admin/settings");
  await page.getByRole("button", { name: "Kinds in Finance", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Kinds in Finance" });
  await expect(dialog.getByRole("listitem")).toHaveText([/Hazard\s*2Falls from height, Fire/, /Risk\s*1Slips/]);
  await dialog.getByRole("button", { name: "Rename Risk", exact: true }).click();
  await dialog.getByRole("combobox", { name: "New name for Risk" }).fill("Hazard");
  await dialog.getByRole("button", { name: "Save the name" }).click();
  await expect(dialog.getByRole("listitem")).toHaveText([/Hazard\s*3Falls from height, Fire, Slips/]);
  expect(renamed).toEqual([{ kind: "Risk", name: "Hazard" }]);
});
