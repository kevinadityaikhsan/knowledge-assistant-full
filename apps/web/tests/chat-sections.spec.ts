import { expect, test } from "@playwright/test";
import { mockApi } from "./fixtures";
import { room } from "./native-fixtures";

test("sections organize chats in the sidebar and the visuals and deleting a section keeps chats", async ({ page }) => {
  await mockApi(page);
  let sections = [{ id: "aaaaaaaaaaaaaaaaaaaaaaaa", name: "Work" }, { id: "bbbbbbbbbbbbbbbbbbbbbbbb", name: "Policies" }];
  let sectionId: string | null = null;
  await page.route("**/api/v1/chat-sections**", (route) => {
    const request = route.request();
    if (request.method() === "POST") sections.push({ id: "cccccccccccccccccccccccc", name: request.postDataJSON().name });
    if (request.method() === "PATCH") sections = sections.map((section) => request.url().endsWith(section.id) ? { ...section, name: request.postDataJSON().name } : section);
    if (request.method() === "PUT") sections = request.postDataJSON().ids.map((id: string) => sections.find((section) => section.id === id)!);
    if (request.method() === "DELETE") { sections = sections.filter((section) => !request.url().endsWith(section.id)); sectionId = null; return route.fulfill({ status: 204 }); }
    return route.fulfill({ json: { items: sections } });
  });
  await page.route(/\/api\/v1\/chatrooms(?:\?.*)?$/, (route) => route.fulfill({ json: { items: new URL(route.request().url()).searchParams.get("section_id") === (sectionId ?? "recent") ? [{ ...room, section_id: sectionId }] : [], has_more: false } }));
  await page.route(`**/api/v1/chatrooms/${room.id}`, (route) => {
    if (route.request().method() === "PATCH") sectionId = route.request().postDataJSON().section_id;
    return route.fulfill({ json: { ...room, section_id: sectionId } });
  });
  await page.route(`**/api/v1/chatrooms/${room.id}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${room.id}`);
  const left = page.getByRole("complementary", { name: "Sidebar", exact: true });
  await left.getByRole("button", { name: `Chat options ${room.title}` }).click();
  await page.getByRole("menuitemradio", { name: "Work", exact: true }).click();
  await expect(left.locator("#chats-section-aaaaaaaaaaaaaaaaaaaaaaaa").getByRole("link")).toContainText(room.title);
  await left.getByRole("button", { name: "Section options Work" }).click();
  await page.getByRole("menuitem", { name: "Move down", exact: true }).click();
  await expect(left.locator('section > div > button[aria-controls^="chats-section-"]')).toHaveText(["Policies", "Work", "Recent"]);
  await page.getByRole("button", { name: "Visuals", exact: true }).click();
  const right = page.getByRole("dialog", { name: "Visuals in your chats", exact: true });
  await expect(right.locator('section > div > button[aria-controls^="visualizations-section-"]')).toHaveText(["Policies", "Work", "Recent"]);
  await expect(right.getByRole("button", { name: room.title, exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await left.getByRole("button", { name: "New section" }).click();
  await page.getByRole("textbox", { name: "Section name" }).fill("Personal");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(left.getByRole("button", { name: "Personal", exact: true })).toBeVisible();
  await left.getByRole("button", { name: "Section options Personal" }).click();
  await page.getByRole("menuitem", { name: "Rename section", exact: true }).click();
  await page.getByRole("textbox", { name: "Section name" }).fill("Ideas");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(left.getByRole("button", { name: "Ideas", exact: true })).toBeVisible();
  await left.getByRole("button", { name: "Section options Work" }).click();
  await page.getByRole("menuitem", { name: "Delete section", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete section", exact: true }).click();
  await expect(left.locator("#chats-section-recent").getByRole("link")).toContainText(room.title);
  await expect(page.getByRole("heading", { name: room.title, exact: true })).toBeVisible();
});

test("chat lists page beyond thirty while a deep link loads an older chat directly", async ({ page }) => {
  await mockApi(page);
  const items = Array.from({ length: 35 }, (_, index) => ({ ...room, id: String(index + 1).padStart(24, "0"), title: `Conversation ${index + 1}` }));
  const last = items.at(-1)!;
  await page.route(/\/api\/v1\/chatrooms(?:\?.*)?$/, (route) => {
    const before = new URL(route.request().url()).searchParams.get("before");
    return route.fulfill({ json: { items: before ? items.slice(30) : items.slice(0, 30), has_more: !before } });
  });
  await page.route(`**/api/v1/chatrooms/${last.id}`, (route) => route.fulfill({ json: last }));
  await page.route(`**/api/v1/chatrooms/${last.id}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${last.id}`);
  await expect(page.getByRole("heading", { name: last.title, exact: true })).toBeVisible();
  const left = page.getByRole("complementary", { name: "Sidebar", exact: true });
  const links = left.getByRole("navigation", { name: "Chats", exact: true }).getByRole("link");
  await expect(links).toHaveCount(30);
  await left.getByRole("button", { name: "Load more chats in Recent" }).click();
  await expect(links).toHaveCount(35);
  await expect(left.getByRole("link", { name: new RegExp(last.title) })).toHaveAttribute("aria-current", "page");
});

test("searching the chats shows the titles that match, and clearing it brings the list back", async ({ page }) => {
  await mockApi(page);
  await page.route(/\/api\/v1\/chatrooms(?:\?.*)?$/, (route) => {
    const words = new URL(route.request().url()).searchParams.get("q");
    const items = ["Travel policy", "Sick leave"].map((title, index) => ({ ...room, id: String(index).padStart(24, "0"), title }));
    return route.fulfill({ json: { items: items.filter((item) => !words || item.title.toLowerCase().includes(words.toLowerCase())), has_more: false } });
  });
  await page.goto("/chat");
  const links = page.getByRole("navigation", { name: "Chats", exact: true }).getByRole("link");
  await expect(links).toHaveText(["Travel policy", "Sick leave"]);
  const search = page.getByRole("searchbox", { name: "Search your chats" });
  await search.fill("leave");
  await expect(links).toHaveText(["Sick leave"]);
  await search.fill("parking");
  await expect(page.getByText("No chat has these words in its title.")).toBeVisible();
  await search.fill("");
  await expect(links).toHaveText(["Travel policy", "Sick leave"]);
});
