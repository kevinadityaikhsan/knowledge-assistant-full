import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

test("starting a new chat closes the visualization library", async ({ page }) => {
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  const trigger = page.getByRole("button", { name: "Visualizations", exact: true });
  const sidebar = page.getByRole("complementary", { name: "Visualizations", exact: true });
  await trigger.focus();
  await trigger.press("Enter");
  await expect(sidebar).toBeVisible();
  await page.getByRole("button", { name: "New chat", exact: true }).last().dispatchEvent("click");
  await expect(page).toHaveURL("/chat");
  await expect(sidebar).toBeHidden();
  await page.getByRole("button", { name: "Visualizations", exact: true }).hover();
  await expect(sidebar).toBeVisible();
});

test("full-height visualization sidebar mirrors chat order and loads expanded rooms", async ({ page }) => {
  await mockApi(page);
  const other = { ...room, id: "555555555555555555555555", title: "Policy questions and financial comparisons across several reporting periods" };
  let reads = 0;
  await mockRooms(page, [other, room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer()], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visualization() }));
  await page.route("**/api/v1/chatrooms/*/visualizations?**", (route) => {
    reads++;
    const items = route.request().url().includes(other.id) ? [] : [{ id: answerId, root_id: answerId, title: "A detailed comparison of financial categories and their changes across both reporting periods", created_at: room.created_at, versions: 1 }];
    return route.fulfill({ json: { items, has_more: false } });
  });
  await page.goto(`/chat/${roomId}`);
  const left = page.getByRole("complementary", { name: "Chat list", exact: true });
  const right = page.getByRole("complementary", { name: "Visualizations", exact: true });
  const toggle = page.getByRole("button", { name: "Visualizations", exact: true });
  await expect(left).toBeVisible();
  await expect(right).toBeHidden();
  expect(reads).toBe(0);
  const before = await page.getByRole("textbox", { name: "Your question" }).boundingBox();
  await toggle.hover();
  await expect(right).toBeVisible();
  expect(await right.getByRole("button").allTextContents()).toEqual(["Recent", other.title, room.title]);
  expect((await left.getByRole("link").allTextContents()).map((title) => title.startsWith(other.title) ? other.title : room.title)).toEqual([other.title, room.title]);
  expect((await right.boundingBox())?.height).toBe((await left.boundingBox())?.height);
  expect(await page.getByRole("textbox", { name: "Your question" }).boundingBox()).toEqual(before);
  expect(reads).toBe(0);
  const group = right.getByRole("button", { name: other.title, exact: true });
  await group.click();
  await expect(group).toHaveAttribute("aria-expanded", "true");
  await expect(right.getByText("No visualizations in this chat.")).toBeVisible();
  expect(reads).toBe(1);
  await group.click();
  await expect(group).toHaveAttribute("aria-expanded", "false");
  await right.getByRole("button", { name: room.title, exact: true }).click();
  await expect(right.getByRole("link", { name: /A detailed comparison/ })).toBeVisible();
  expect(await right.getByRole("navigation").evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
  await page.getByRole("textbox", { name: "Your question" }).hover();
  await expect(right).toBeHidden();
  await expect(left).toBeVisible();
});

test("a view in another chat opens its conversation without exposing other room history", async ({ page }) => {
  await mockApi(page);
  const other = { ...room, id: "555555555555555555555555", title: "Another conversation" };
  await mockRooms(page, [room, other]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.route(`**/api/v1/chatrooms/${other.id}/messages?**`, (route) => route.fulfill({ json: { items: [{ ...answer(), chatroom_id: other.id }], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visualization() }));
  await page.route(`**/api/v1/chatrooms/${other.id}/visualizations?**`, (route) => route.fulfill({ json: { items: [{ id: answerId, root_id: answerId, title: "Revenue comparison", created_at: room.created_at, versions: 1 }], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization/versions`, (route) => route.fulfill({ json: { items: [{ id: answerId, title: "Revenue comparison", parent_id: null, created_at: room.created_at }], has_more: false, chatroom_id: other.id } }));
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("button", { name: "Visualizations", exact: true }).hover();
  const sidebar = page.getByRole("complementary", { name: "Visualizations", exact: true });
  await sidebar.getByRole("button", { name: other.title, exact: true }).click();
  await sidebar.getByRole("link", { name: /Revenue comparison/ }).click();
  await expect(page).toHaveURL(`/chat/${other.id}?view=${answerId}`);
  const viewer = page.getByRole("dialog", { name: "Revenue comparison" });
  await expect(viewer.frameLocator("iframe").locator("output")).toHaveText("1200 USD");
  await expect(sidebar).toBeHidden();
  await viewer.getByRole("button", { name: "Close expanded view" }).click();
  await expect(page).toHaveURL(`/chat/${other.id}`);
  await expect(page.getByRole("heading", { name: other.title, exact: true })).toBeVisible();
});

test.describe("touch sidebar", () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 1000 } });
  test("tap opens and closes the grouped sidebar without horizontal overflow", async ({ page }) => {
    await mockApi(page);
    await mockRooms(page, [room]);
    await page.goto("/chat");
    const trigger = page.getByRole("button", { name: "Visualizations", exact: true });
    const sidebar = page.getByRole("complementary", { name: "Visualizations", exact: true });
    await expect(sidebar).toBeHidden();
    await trigger.tap();
    await expect(sidebar).toBeVisible();
    await expect(sidebar.getByRole("button", { name: room.title, exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await trigger.tap();
    await expect(sidebar).toBeHidden();
  });
});

test("a view of the shown chat opened from the sidebar adds no history entry", async ({ page }) => {
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer()], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visualization() }));
  await page.route(`**/api/v1/chatrooms/${roomId}/visualizations?**`, (route) => route.fulfill({ json: { items: [{ id: answerId, root_id: answerId, title: "Revenue comparison", created_at: room.created_at, versions: 1 }], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization/versions`, (route) => route.fulfill({ json: { items: [{ id: answerId, title: "Revenue comparison", parent_id: null, created_at: room.created_at }], has_more: false, chatroom_id: roomId } }));
  await page.goto(`/chat/${roomId}`);
  const entries = await page.evaluate(() => history.length);
  await page.getByRole("button", { name: "Visualizations", exact: true }).hover();
  const sidebar = page.getByRole("complementary", { name: "Visualizations", exact: true });
  await sidebar.getByRole("button", { name: room.title, exact: true }).click();
  await sidebar.getByRole("link", { name: /Revenue comparison/ }).click();
  const viewer = page.getByRole("dialog", { name: "Revenue comparison" });
  await expect(viewer).toBeVisible();
  await viewer.getByRole("button", { name: "Close expanded view" }).click();
  await expect(viewer).toHaveCount(0);
  await expect(page).toHaveURL(new RegExp(`/chat/${roomId}$`));
  expect(await page.evaluate(() => history.length)).toBe(entries);
});
