import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import type { ActivityMessage } from "@ag-ui/core";
import { mockApi, mockRooms } from "./fixtures";
import { answerId, date, room, roomId } from "./native-fixtures";
import type { DashboardFigure } from "../src/lib/figures";
import type { Message } from "../src/lib/types";
import type { Visualization } from "../src/lib/visualizations";

// The dashboard the API materializer produces for Table 1.1, which test_dashboard.py keeps current.
const dashboard: DashboardFigure = JSON.parse(readFileSync(join(__dirname, "figure-dashboard.json"), "utf8"));
const activity: ActivityMessage = { id: "dash-activity", role: "activity", activityType: "knowledge-figure", content: dashboard };
const citations = [1, 2, 3].map((n) => ({
  n,
  document_id: "workbook",
  filename: "Pupil absence tables - England 2018-2019.xlsx",
  page_start: 2,
  page_end: 2,
  worksheet: "Table 1.1",
  cell_range: "B10:I52",
  snippet: "Verified SQL over the native workbook",
  document_status: "indexed" as const,
}));

async function savedDashboard(page: Page) {
  const answer: Message = {
    id: answerId,
    chatroom_id: roomId,
    role: "assistant",
    content: "Special schools have the highest overall absence rate at 10.1%. [1][2]",
    created_at: date,
    status: "completed",
    visualization_id: answerId,
    visualization_root_id: answerId,
    user_message_id: "question",
    citations,
    parts: [
      { type: "text", id: "text", text: "Special schools have the highest overall absence rate at 10.1%. [1][2]" },
      { type: "activity", id: activity.id },
    ],
    usage: { cost_usd: 0.02, input_tokens: 200, output_tokens: 200 },
    reasoning_effort: "medium",
  };
  const visual: Visualization = {
    id: answerId,
    title: dashboard.title,
    activities: [structuredClone(activity)],
    view: { state: {} },
    revision: 1,
    updated_at: date,
    read_only: false,
    citations,
  };
  const patches: unknown[] = [];
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization/versions`, (route) =>
    route.fulfill({
      json: {
        chatroom_id: roomId,
        items: [{ id: answerId, title: dashboard.title, created_at: date }],
      },
    }),
  );
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => {
    if (route.request().method() !== "PATCH") return route.fulfill({ json: visual });
    const body = route.request().postDataJSON();
    patches.push(body);
    visual.view.state[body.activity_id] = body.state;
    visual.revision++;
    return route.fulfill({ json: { id: visual.id, revision: visual.revision, view: visual.view, updated_at: date } });
  });
  return patches;
}

for (const width of [390, 1440]) {
  for (const colorScheme of ["light", "dark"] as const) {
    test(`a saved dashboard renders KPI cards, charts and notes at ${width} px in ${colorScheme}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      await savedDashboard(page);
      await page.goto(`/chat/${roomId}`);
      const shown = page.locator(`[data-figure="${activity.id}"]`);
      await expect(shown).toContainText(dashboard.headline!);
      await expect(shown.locator("[data-kpi]")).toHaveCount(4);
      await expect(shown.locator('[data-kpi="Special schools"]')).toContainText("10.1");
      await expect(shown.locator('[data-kpi="Special schools"]')).toContainText("-0.1 pp");
      await expect(shown.locator('[data-panel="t0-p0"] [data-chart="echarts"] svg')).toBeVisible();
      await expect(shown.locator('[data-panel="t0-p1"] [data-chart="echarts"] svg')).toBeVisible();
      await expect(shown.getByRole("list", { name: "Notes" })).toContainText("missed sessions");
      const overflow = await shown.evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(overflow).toBeLessThanOrEqual(1);
    });
  }
}

test("dashboard tabs, KPI cross-filter, cells and CSV export work together", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const patches = await savedDashboard(page);
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator(`[data-figure="${activity.id}"]`);

  await shown.locator('[data-kpi="Special schools"]').click();
  await expect(shown.locator("[data-cross-filter]")).toContainText("Focused: Special schools");
  await expect.poll(() => patches.at(-1)).toMatchObject({ activity_id: activity.id, state: { filter: "Special schools" } });

  await shown.getByRole("tab", { name: "Special schools breakdown" }).click();
  const tablePanel = shown.locator('[data-panel="t1-p1"]');
  await expect(tablePanel.getByRole("row")).toHaveCount(2);
  await expect(tablePanel.getByRole("row").nth(1)).toContainText("Special schools");

  await shown.locator("[data-cross-filter]").click();
  await expect(shown.locator("[data-cross-filter]")).toHaveCount(0);
  await expect(tablePanel.getByRole("row")).toHaveCount(4);

  await page.getByRole("button", { name: "Cells" }).click();
  await expect(shown.locator('[data-kpi="All schools overall absence"] [data-address]')).toHaveText(", cell I17");

  await page.getByRole("button", { name: "Download", exact: true }).hover();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("menuitem", { name: "csv", exact: true }).click(),
  ]);
  const csv = await readFile((await download.path())!, "utf8");
  expect(csv).toContain("2018/19 cell");
  expect(csv).toContain("B28");
  expect(csv).toContain("I50");
  expect(csv).toContain("Special schools");
});

test("desktop Insight Canvas opens side-by-side while keeping the chat composer live", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await savedDashboard(page);
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator(`[data-figure="${activity.id}"]`);
  await shown.getByRole("button", { name: "Open Insight Canvas" }).click();

  const canvas = page.locator("aside[data-insight-canvas]");
  await expect(canvas).toBeVisible();
  await expect(canvas.locator("[data-dashboard]")).toBeVisible();
  await expect(canvas.locator('[data-panel="t0-p0"] [data-chart="echarts"] svg')).toBeVisible();

  const composer = page.getByRole("textbox", { name: "Your question" });
  await expect(composer).toBeVisible();
  await composer.fill("Compare authorised and unauthorised absence");
  await expect(composer).toHaveValue("Compare authorised and unauthorised absence");

  await canvas.getByRole("button", { name: "Close Insight Canvas" }).click();
  await expect(canvas).toHaveCount(0);
});
