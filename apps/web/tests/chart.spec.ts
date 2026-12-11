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
  await expect(figure.locator("svg.recharts-surface").first()).toBeVisible();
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

// The second title fits its 276 px line at the 12 px it is drawn in, and would not at the page's 16 px.
for (const [name, lines] of [["Overall absence rate in state-funded primary schools, 2018/19 (%)", 2], ["Secondary overall absence, 2018/19 (%)", 1]] as const) test(`a scatter of two measures names its horizontal axis in ${lines} line(s) and the row of each dot`, async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 1000 });
  const areas = [["Leeds", 3.1, 8.2], ["York", 4.2, 9.1], ["Hull", 5.0, 12.4]]
    .map(([area, rate, share]) => ({ area, rate, rate_shown: `${rate}`, share, share_shown: `${share}`, _name: area }));
  const figure = await show(page, {
    component: "Chart", chartType: "scatter", data: { "@path": "/q1" }, xKey: "rate", series: ["share"], showLegend: true, yAxis: { label: "Persistent absentees (%)" },
  }, { q1: [{ ...areas[0], _labels: { area: "Area", rate: name, share: "Persistent absentees (%)" } }, ...areas.slice(1)] });
  const title = figure.locator("svg text").filter({ hasText: name.slice(0, 18) });
  await expect(title.locator("tspan")).toHaveCount(lines);
  expect((await title.locator("tspan").allTextContents()).join(" ")).toBe(name);
  const [words, drawing, marks] = await Promise.all([title, figure.locator(".recharts-wrapper > svg"), figure.locator(".recharts-xAxis-tick-labels")].map((part) => part.boundingBox()));
  expect(words!.x).toBeGreaterThanOrEqual(drawing!.x);
  expect(words!.x + words!.width).toBeLessThanOrEqual(drawing!.x + drawing!.width);
  expect(words!.y + words!.height).toBeLessThanOrEqual(drawing!.y + drawing!.height);
  expect(words!.y).toBeGreaterThanOrEqual(marks!.y + marks!.height);
  await expect(figure.locator(".recharts-legend-wrapper")).toContainText("Persistent absentees (%)");
  await figure.locator(".recharts-scatter path").nth(1).hover();
  for (const text of ["York", name, "4.2", "9.1"]) await expect(figure.locator(".recharts-tooltip-wrapper")).toContainText(text);
  await expect(figure.locator("table.sr-only")).toContainText("York: 4.2");
});

test("a line of counts near zero has an axis from zero and shows a count of zero whole", async ({ page }) => {
  const counts = [["2023/24", 0, 900], ["2024/25", 80, 995], ["2025/26", 0, 700]]
    .map(([period, farming, building]) => ({ period, farming, farming_shown: `${farming}`, building, building_shown: `${building}` }));
  const figure = await show(page, {
    component: "Chart", chartType: "line", data: { "@path": "/q1" }, xKey: "period", series: ["farming", "building"],
  }, { q1: counts });
  const ticks = await figure.locator(".recharts-yAxis-tick-labels text").allTextContents();
  expect(Number(ticks[0])).toBe(0);
  await expect(figure.locator(".recharts-line-dots")).toHaveCount(2);
  await expect(figure.locator(".recharts-line-dots[clip-path]")).toHaveCount(0);
});

for (const xKey of ["area", "size"]) test(`a scatter of two series over ${xKey} draws each series' own values`, async ({ page }) => {
  const absence = [["Leeds", 10, 4, 8], ["York", 20, 2, 6], ["Hull", 30, 3, 7]]
    .map(([area, size, primary, secondary]) => ({ area, size, primary, primary_shown: `${primary}`, secondary, secondary_shown: `${secondary}` }));
  const figure = await show(page, {
    component: "Chart", chartType: "scatter", data: { "@path": "/q1" }, xKey, series: [{ key: "primary", label: "Primary (%)" }, { key: "secondary", label: "Secondary (%)" }],
  }, { q1: absence });
  const heights = await figure.locator(".recharts-scatter").evaluateAll((groups) => groups.map((group) => [...group.querySelectorAll("path")].map((dot) => dot.getBoundingClientRect().y)));
  expect(heights.map((dots) => dots.length)).toEqual([3, 3]);
  // Every secondary value is four above its area's primary value, which puts its dot higher.
  const gaps = heights[0].map((y, at) => Math.round(y - heights[1][at]));
  expect(gaps[0]).toBeGreaterThan(20);
  expect(new Set(gaps).size).toBe(1);
  await figure.locator(".recharts-scatter").nth(1).locator("path").first().hover();
  await expect(figure.locator(".recharts-tooltip-wrapper")).toContainText("Secondary (%)");
  await expect(figure.locator(".recharts-tooltip-wrapper")).toContainText("8");
});

test("a bar of zero is labelled when the other bars are not", async ({ page }) => {
  const zero = [...kinds, { kind: "Drowning", injuries: 0, injuries_shown: "0" }];
  const figure = await show(page, {
    component: "Chart", chartType: "bar", data: { "@path": "/q1" }, xKey: "kind",
    series: [{ key: "injuries", label: "Reported injuries" }], yAxis: { min: 0 },
  }, { q1: zero });
  const labels = (await figure.locator(".recharts-label-list text").allTextContents()).map((text) => text.trim());
  expect(labels).toEqual(["0"]);
});

test("a pie's slices name their values without being asked", async ({ page }) => {
  const figure = await show(page, {
    component: "Chart", chartType: "pie", data: { "@path": "/q1" }, xKey: "kind", series: [{ key: "injuries", label: "Reported injuries" }],
  }, { q1: kinds });
  const slices = (await figure.locator("text.recharts-pie-label-text").allTextContents()).map((text) => text.trim());
  expect(slices).toEqual(["16,812", "10,216", "6,151", "6,232"]);
});
