import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { room, roomId } from "./native-fixtures";

// A comparison table as a model streams it, a few characters at a time.
const answer = [
  "Special schools have the highest rates. [1]\n\n",
  "| School type | 2017/18 | 2018/19 |\n|---|---|---|\n",
  "| Primary | 4.2 | 4.0 |\n| Secondary | 5.5 | 5.5 |\n| Special | 10.2 | 10.1 |\n\n",
  "Rates are the percentage of sessions missed. [1]",
].join("");
const chunks = answer.match(/[\s\S]{1,6}/g) ?? [];

test("a streamed Markdown table settles with little layout shift", async ({ page, request }, info) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", chunks, delay: 30 } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  await page.evaluate(() => {
    const shifts: number[] = [];
    (window as unknown as { shifts: number[] }).shifts = shifts;
    new PerformanceObserver((list) => list.getEntries().forEach((entry) => shifts.push((entry as unknown as { value: number }).value))).observe({ type: "layout-shift" });
  });
  await page.getByRole("textbox", { name: "Your question" }).fill("Compare the rates in a table");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator("[data-answer]").last().getByRole("table")).toBeVisible();
  await expect(page.locator("[data-answer]").last()).toContainText("percentage of sessions missed");
  const shifts = await page.evaluate(() => (window as unknown as { shifts: number[] }).shifts);
  const total = shifts.reduce((sum, value) => sum + value, 0);
  info.annotations.push({ type: "layout-shift", description: `${total.toFixed(4)} over ${shifts.length} shifts` });
  console.log(`layout-shift ${total.toFixed(4)} over ${shifts.length} shifts`);
  expect(total).toBeLessThan(0.05);
});

test.afterEach(async ({ request }) => {
  await request.post("/api/copilotkit", { headers: { Authorization: "Bearer fixture" }, data: { method: "agent/stop", params: { agentId: "default", threadId: roomId } } });
});
