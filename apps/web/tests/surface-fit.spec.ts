import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

// A calculator as the visual agent writes it: a long formula, two fields and a guarded result.
const components = [
  { id: "root", component: "Card", children: ["formula", "absent", "possible", "result"] },
  { id: "formula", component: "Math", block: true, value: String.raw`\text{Overall absence rate} = \frac{\text{Total overall absence sessions}}{\text{Total sessions possible}} \times 100` },
  { id: "absent", component: "TextField", label: "Absence sessions", variant: "number", value: { "@path": "/a" } },
  { id: "possible", component: "TextField", label: "Possible sessions", variant: "number", value: { "@path": "/b" } },
  { id: "result", component: "Text", text: { "@call": "calc", args: { expression: "a == '' || b == '' || b * 1 == 0 ? '—' : round(a * 1 / (b * 1) * 100, 1)", a: { "@path": "/a" }, b: { "@path": "/b" } } } },
];

test("a calculator keeps its formula in a phone's column and shows a result once both fields hold numbers", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await mockApi(page);
  const visual = visualization();
  const create = (visual.activities[0].content.operations as { createSurface: { components: unknown[]; dataModel?: unknown } }[])[0].createSurface;
  create.components = components;
  create.dataModel = { a: "", b: "" };
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer()], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
  await page.goto(`/chat/${roomId}`);
  const figure = page.locator("[data-activity-id]");
  await expect(figure.getByText("—", { exact: true })).toBeVisible();
  // The formula is wider than the column, and it scrolls inside the visual instead of spilling out of it.
  expect(await figure.locator(".katex-display").evaluate((node) => node.scrollWidth > node.clientWidth)).toBe(true);
  expect(await figure.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
  await figure.locator("input").nth(0).fill("70");
  await figure.locator("input").nth(1).fill("1500");
  await expect(figure.getByText("4.7", { exact: true })).toBeVisible();
});

test("a long table scrolls inside the answer under its header and shows that more rows follow", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await mockApi(page);
  const visual = visualization();
  const create = (visual.activities[0].content.operations as { createSurface: { components: unknown[]; dataModel?: unknown } }[])[0].createSurface;
  create.components = [{ id: "root", component: "Table", columns: ["Area", "Rate (%)"], rows: Array.from({ length: 60 }, (_, n) => [`Area ${n}`, `${n}.0`]), stickyHeader: true }];
  create.dataModel = {};
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer()], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
  await page.goto(`/chat/${roomId}`);
  const table = page.locator("[data-activity-id] .a2ui-std-table-wrap");
  await expect(table).toHaveCSS("background-image", /gradient/);
  expect((await table.boundingBox())!.height).toBeLessThanOrEqual(480);
  await table.evaluate((node) => node.scrollTo(0, node.scrollHeight));
  await expect(table.getByText("Area 59", { exact: true })).toBeInViewport();
  await expect(table.getByText("Rate (%)", { exact: true })).toBeInViewport();
});

test("a chart keeps a long value-axis label inside its drawing", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await mockApi(page);
  const visual = visualization();
  const create = (visual.activities[0].content.operations as { createSurface: { components: unknown[]; dataModel?: unknown } }[])[0].createSurface;
  create.components = [{ id: "root", component: "Chart", chartType: "line", data: { "@path": "/d" }, xKey: "year", series: ["rate"], yAxis: { label: "Overall absence rate (%)" } }];
  create.dataModel = { d: [{ year: "2017", rate: 4.8 }, { year: "2018", rate: 4.7 }] };
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer()], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
  await page.goto(`/chat/${roomId}`);
  const label = page.getByText("Overall absence rate (%)", { exact: true });
  const drawing = page.locator(".recharts-wrapper > svg").first();
  await expect.poll(async () => (await label.boundingBox())!.y - (await drawing.boundingBox())!.y).toBeGreaterThanOrEqual(0);
});
