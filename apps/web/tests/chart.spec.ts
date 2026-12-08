import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

// Rows as the server fills them: numbers to plot, each beside the text its source writes.
const kinds = [
  ["Slips, trips or falls on same level", 16812, "16,812"], ["Injured while handling, lifting or carrying", 10216, "10,216"],
  ["Struck by moving, including flying/falling, object", 6151, "6,151"], ["Acts of violence", 6232, "6,232"],
].map(([kind, injuries, shown]) => ({ kind, injuries, injuries_shown: shown }));
const rates = [["2014/15", 4.0, "4.0"], ["2015/16", 4.0, "4.0"], ["2016/17", 4.0, "4.0"], ["2017/18", 4.2, "4.2"], ["2018/19", 4.0, "4.0"]]
  .map(([period, rate, shown]) => ({ period, rate, rate_shown: shown }));

async function show(page: import("@playwright/test").Page, chart: Record<string, unknown>, data: Record<string, unknown>) {
  await mockApi(page);
  const visual = visualization();
  const create = (visual.activities[0].content.operations as { createSurface: { components: unknown[]; dataModel: unknown } }[])[0].createSurface;
  create.components = [{ id: "root", ...chart }];
  create.dataModel = data;
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer()], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
  await page.goto(`/chat/${roomId}`);
  const figure = page.locator("[data-activity-id] figure").first();
  await expect(figure.locator("svg.recharts-surface")).toBeVisible();
  return figure;
}

test("a horizontal bar chart on a phone wraps its long labels and writes each count as its source does", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 1000 });
  const figure = await show(page, {
    component: "Chart", chartType: "bar", layout: "horizontal", data: { "@path": "/q1" }, xKey: "kind",
    series: [{ key: "injuries", label: "Reported injuries" }], showValueLabels: true, yAxis: { label: "Reported injuries" },
  }, { q1: kinds });
  const texts = (await figure.locator("svg.recharts-surface text").allTextContents()).map((text) => text.trim());
  expect(texts.some((text) => text.endsWith("…"))).toBe(false);
  const shown = (await figure.locator("svg.recharts-surface text tspan").allTextContents()).join(" ");
  expect(shown).toContain("flying/falling, object");
  expect(texts).toContain("16,812");
  // One series needs no legend, and the screen reader's table names the series, never its key.
  await expect(figure.locator(".recharts-legend-wrapper")).toHaveCount(0);
  await expect(figure.locator("table.sr-only")).toContainText("Reported injuries");
  await expect(figure.locator("table.sr-only")).toContainText("16,812");
  await expect(figure.locator("table.sr-only")).not.toContainText("injuries_shown");
});

test("a line keeps its source's trailing zero, runs straight between years and steps its axis in round numbers", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const figure = await show(page, {
    component: "Chart", chartType: "line", data: { "@path": "/q1" }, xKey: "period", series: [{ key: "rate", label: "Overall absence (%)" }], showValueLabels: true,
  }, { q1: rates });
  await expect(figure.locator("svg.recharts-surface text").filter({ hasText: /^4\.0$/ }).first()).toBeVisible();
  const curve = await figure.locator(".recharts-line-curve").first().getAttribute("d");
  expect(curve).not.toMatch(/C/);
  const ticks = (await figure.locator(".recharts-yAxis-tick-labels text").allTextContents()).map(Number);
  expect(ticks.length).toBeGreaterThan(2);
  const steps = new Set(ticks.slice(1).map((tick, i) => Math.round((tick - ticks[i]) * 1000) / 1000));
  expect(steps.size).toBe(1);
  const step = [...steps][0];
  expect([1, 2, 2.5, 5]).toContain(Math.round((step / 10 ** Math.floor(Math.log10(step))) * 10) / 10);
});
