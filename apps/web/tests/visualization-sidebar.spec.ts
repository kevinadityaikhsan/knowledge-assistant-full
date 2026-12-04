import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

test("the visuals follow the order of the chats and load when a chat is opened", async ({ page }) => {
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
  const chats = page.getByRole("navigation", { name: "Chats", exact: true });
  const visuals = page.getByRole("dialog", { name: "Visuals in your chats", exact: true });
  await expect(chats.getByRole("link")).toHaveText([other.title, room.title]);
  expect(reads).toBe(0);
  await page.getByRole("button", { name: "Visuals", exact: true }).click();
  // The open chat starts expanded, and every other chat loads its visuals once opened.
  await expect(visuals.getByRole("link", { name: /A detailed comparison/ })).toBeVisible();
  expect(reads).toBe(1);
  const group = visuals.getByRole("button", { name: other.title, exact: true });
  await group.click();
  await expect(visuals.getByText("No visualizations in this chat.")).toBeVisible();
  expect(reads).toBe(2);
  await group.click();
  await expect(group).toHaveAttribute("aria-expanded", "false");
  expect(await visuals.getByRole("navigation").evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
  await page.keyboard.press("Escape");
  await expect(visuals).toBeHidden();
  await expect(chats).toBeVisible();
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
  await page.getByRole("button", { name: "Visuals", exact: true }).click();
  const sidebar = page.getByRole("dialog", { name: "Visuals in your chats", exact: true });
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

test.describe("on a phone", () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 1000 } });
  test("the visuals open and close without horizontal overflow", async ({ page }) => {
    await mockApi(page);
    await mockRooms(page, [room]);
    await page.goto("/chat");
    const visuals = page.getByRole("dialog", { name: "Visuals in your chats", exact: true });
    await page.getByRole("button", { name: "Visuals", exact: true }).tap();
    await expect(visuals.getByRole("button", { name: room.title, exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await visuals.getByRole("button", { name: "Close", exact: true }).tap();
    await expect(visuals).toBeHidden();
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
  await page.getByRole("button", { name: "Visuals", exact: true }).click();
  const sidebar = page.getByRole("dialog", { name: "Visuals in your chats", exact: true });
  await sidebar.getByRole("link", { name: /Revenue comparison/ }).click();
  const viewer = page.getByRole("dialog", { name: "Revenue comparison" });
  await expect(viewer).toBeVisible();
  await viewer.getByRole("button", { name: "Close expanded view" }).click();
  await expect(viewer).toHaveCount(0);
  await expect(page).toHaveURL(new RegExp(`/chat/${roomId}$`));
  expect(await page.evaluate(() => history.length)).toBe(entries);
});
