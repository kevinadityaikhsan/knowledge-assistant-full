import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ActivityMessage } from "@ag-ui/core";
import { mockApi, mockRooms } from "./fixtures";
import { answerId, date, room, roomId } from "./native-fixtures";
import type { LineFigure } from "../src/lib/figures";
import type { Message } from "../src/lib/types";
import type { ControlState, Visualization } from "../src/lib/visualizations";

// The line figure the API materializer produces for Table 1.1, which an API test keeps current.
const figure: LineFigure = JSON.parse(readFileSync(join(__dirname, "figure-line.json"), "utf8"));
const citations = [{ n: 1, document_id: "workbook", filename: figure.source.document, page_start: 2, page_end: 2, worksheet: "Table 1.1", cell_range: "B10:I52", snippet: "Verified SQL", document_status: "indexed" as const }];

async function savedLine(page: Page, content: LineFigure = figure, view: ControlState = {}) {
  const activity: ActivityMessage = { id: "line-activity", role: "activity", activityType: "knowledge-figure", content };
  const answer: Message = { id: answerId, chatroom_id: roomId, role: "assistant", content: "", created_at: date, status: "completed", visualization_id: answerId,
    visualization_root_id: answerId, user_message_id: "question", citations, parts: [{ type: "activity", id: activity.id }], usage: { cost_usd: 0.01, input_tokens: 1, output_tokens: 1 }, reasoning_effort: "low" };
  const visual: Visualization = { id: answerId, title: content.title, activities: [activity], view: { state: { [activity.id]: view } }, revision: 1, updated_at: date, read_only: false, citations };
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => {
    if (route.request().method() === "PATCH") return route.fulfill({ json: { id: answerId, revision: 2, view: { state: {} }, updated_at: date } });
    return route.fulfill({ json: visual });
  });
}

for (const width of [390, 1440]) {
  for (const colorScheme of ["light", "dark"] as const) {
    test(`a line figure draws each school type with its latest cell at ${width} px in ${colorScheme}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      await savedLine(page);
      await page.goto(`/chat/${roomId}`);
      const shown = page.locator('[data-figure="line-activity"]');
      await expect(shown.locator("figcaption").getByText(figure.title)).toBeVisible();
      // The legend names each line, its latest value and server-computed change badge.
      await expect(shown.getByRole("list", { name: "Lines" }).getByRole("listitem")).toHaveText([
        /primary schools\s*4\.0, cell I28\s*0\.0 pp$/,
        /secondary schools\s*5\.5, cell I39\s*\+0\.2 pp$/,
        /Special schools\s*10\.1, cell I50\s*\+0\.8 pp$/,
      ]);
      await expect(shown.locator("figcaption")).toContainText("cells E28:I50");
      await expect(shown.locator("[data-insights]")).toContainText("+0.8 pp");
      const svg = shown.locator('[data-chart="echarts"] svg');
      await expect(svg).toBeVisible();
      for (const label of ["0", "5", "10", "15", "%"]) await expect(svg).toContainText(label);
      expect(await svg.locator("path").count()).toBeGreaterThan(6);
      const overflow = await shown.evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(overflow).toBeLessThanOrEqual(1);
      if (width === 1440) {
        const gap = await shown.getByRole("list", { name: "Lines" }).evaluate((list) => {
          const [first, second] = [...list.children].map((item) => item.getBoundingClientRect());
          return second.left - first.right;
        });
        expect(gap).toBeGreaterThanOrEqual(16);
      }
    });
  }
}

test("the table view lists every value with its cell, and a missing value leaves a gap", async ({ page }) => {
  const lines = figure.lines.map((item, at) => at === 0 ? { ...item, values: item.values.map((v, i) => i === 2 ? null : v), shown: item.shown.map((v, i) => i === 2 ? null : v), cells: item.cells.map((v, i) => i === 2 ? null : v) } : item);
  await savedLine(page, { ...figure, lines });
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="line-activity"]');
  const svg = shown.locator('[data-chart="echarts"] svg');
  await expect(svg).toBeVisible();
  // A missing middle period splits that series' stroke path into two disconnected move commands.
  const splitPaths = await svg.evaluate((node) => [...node.querySelectorAll("path")].filter((p) => (p.getAttribute("d")?.match(/M/g)?.length ?? 0) >= 2 && p.getAttribute("fill") === "none").length);
  expect(splitPaths).toBeGreaterThanOrEqual(1);
  await expect(shown.getByRole("list", { name: "Lines" })).toBeVisible();
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await expect(shown.getByRole("list", { name: "Lines" })).toHaveCount(0);
  await expect(shown.getByRole("row").nth(1)).toHaveText(/State-funded primary schools\s*4\.0, cell E28.*Missing.*4\.0, cell I28/);
});

test("a figure saved in the table view draws its chart when switched back", async ({ page }) => {
  await savedLine(page, figure, { view: "table" });
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="line-activity"]');
  await expect(shown.getByRole("table")).toBeVisible();
  await expect(shown.getByRole("list", { name: "Lines" })).toHaveCount(0);
  await page.getByRole("button", { name: "Chart", exact: true }).click();
  await expect(shown.getByRole("list", { name: "Lines" })).toBeVisible();
  await expect(shown.locator('[data-chart="echarts"] svg')).toBeVisible();
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await page.getByRole("button", { name: "Chart", exact: true }).click();
  await page.setViewportSize({ width: 390, height: 900 });
  await expect.poll(() => shown.locator('[data-chart="echarts"] svg').evaluate((svg) => svg.getBoundingClientRect().width)).toBeLessThan(380);
});

test("large values and many periods keep their labels inside the chart and apart", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const periods = Array.from({ length: 18 }, (_, n) => `Year / ${2001 + n}`);
  const lines = figure.lines.slice(0, 2).map((item, at) => ({ ...item, values: periods.map((_, n) => 1_500_000 + at * 900_000 + n * 1000),
    shown: periods.map(() => "Rp 1,500,000"), cells: periods.map((_, n) => `B${n + 2}`) }));
  await savedLine(page, { ...figure, periods, lines, unit: null });
  await page.goto(`/chat/${roomId}`);
  const svg = page.locator('[data-figure="line-activity"] [data-chart="echarts"] svg');
  await expect(svg).toBeVisible();
  const fits = await svg.evaluate((node) => {
    const box = node.getBoundingClientRect();
    const labels = [...node.querySelectorAll("text")].map((text) => ({ text: text.textContent ?? "", rect: text.getBoundingClientRect() })).filter((item) => item.rect.width > 0);
    const periodLabels = labels.filter((item) => item.text.startsWith("Year /")).sort((a, b) => a.rect.left - b.rect.left);
    return {
      inside: labels.every((item) => item.rect.left >= box.left - 2 && item.rect.right <= box.right + 2),
      apart: periodLabels.every((item, at) => at === 0 || item.rect.left >= periodLabels[at - 1].rect.right - 1),
      shown: periodLabels.length,
    };
  });
  expect(fits.inside && fits.apart).toBe(true);
  expect(fits.shown).toBeGreaterThan(0);
  expect(fits.shown).toBeLessThan(18);
});

test("arrow keys and the pointer read out a period's values", async ({ page }) => {
  await savedLine(page);
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="line-activity"]');
  const chart = shown.getByRole("img", { name: /Arrow keys read out each period/ });
  await expect(shown.locator('[data-chart="echarts"] svg')).toBeVisible();
  await chart.focus();
  await page.keyboard.press("End");
  const readout = shown.locator("[aria-live]");
  await expect(readout).toHaveText(/^2018\/19 · State-funded primary schools 4\.0 · State-funded secondary schools 5\.5 · Special schools 10\.1$/);
  await page.keyboard.press("ArrowLeft");
  await expect(readout).toContainText("2017/18");
  await page.keyboard.press("Escape");
  await expect(readout).toHaveText("");
  const box = await chart.boundingBox();
  await page.mouse.move(box!.x + 60, box!.y + box!.height / 2);
  await expect(readout).toContainText("2014/15");
});

test("a line figure renders a verified headline, highlight and dashed baseline", async ({ page }) => {
  await savedLine(page, {
    ...figure,
    headline: "Special schools rose +0.8 pp from 2014/15 to 2018/19",
    highlight: "Special schools",
    baseline: "State-funded secondary schools",
  });
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="line-activity"]');
  await expect(shown.locator("figcaption")).toContainText("Special schools rose +0.8 pp from 2014/15 to 2018/19");
  await expect(shown.locator(".border-dashed").first()).toBeVisible();
  await expect(shown.locator('[data-chart="echarts"] svg path[stroke-dasharray][stroke-width="1.5"]')).toHaveCount(1);
});

test("line lenses switch between actual, change and indexed views and legend clicks open drill-down", async ({ page }) => {
  await savedLine(page);
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="line-activity"]');
  const lenses = shown.locator("[data-lens]");
  await expect(lenses).toBeVisible();
  await lenses.getByRole("button", { name: "Change" }).click();
  await expect(lenses.getByRole("button", { name: "Change" })).toHaveAttribute("aria-pressed", "true");
  await expect(shown.locator('[data-chart="echarts"] svg')).toContainText("pp");
  await lenses.getByRole("button", { name: "Indexed" }).click();
  await expect(lenses.getByRole("button", { name: "Indexed" })).toHaveAttribute("aria-pressed", "true");
  await expect(shown.locator('[data-chart="echarts"] svg')).toContainText("Index (100)");
  await shown.getByRole("list", { name: "Lines" }).getByRole("listitem").last().click();
  const bar = shown.locator("[data-drilldown]");
  await expect(bar).toBeVisible();
  await expect(bar).toContainText("Special schools");
  await bar.getByRole("button", { name: "Dismiss exploration actions" }).click();
  await expect(bar).toHaveCount(0);
});
