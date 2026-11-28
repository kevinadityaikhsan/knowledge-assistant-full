import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ActivityMessage } from "@ag-ui/core";
import { mockApi, mockRooms } from "./fixtures";
import { answerId, date, room, roomId } from "./native-fixtures";
import type { VisualContent } from "../src/lib/figures";
import type { Message } from "../src/lib/types";
import type { Visualization } from "../src/lib/visualizations";

function loadFixture(name: string): VisualContent {
  return JSON.parse(readFileSync(join(__dirname, name), "utf8"));
}

async function savedVisual(page: Page, content: VisualContent) {
  const activity: ActivityMessage = { id: "vis-activity", role: "activity", activityType: "knowledge-figure", content };
  const citations = content.sources.map((n) => ({
    n,
    document_id: `doc-${n}`,
    filename: content.documents[String(n)] ?? "Document",
    page_start: 1,
    page_end: 1,
    snippet: "Verified source",
    document_status: "indexed" as const,
  }));
  const answer: Message = {
    id: answerId,
    chatroom_id: roomId,
    role: "assistant",
    content: "Concise prose takeaway [1].",
    created_at: date,
    status: "completed",
    visualization_id: answerId,
    visualization_root_id: answerId,
    user_message_id: "question",
    citations,
    parts: [{ type: "text", id: "t1", text: "Concise prose takeaway [1]." }, { type: "activity", id: activity.id }],
    usage: { cost_usd: 0.01, input_tokens: 1, output_tokens: 1 },
    reasoning_effort: "medium",
  };
  const visual: Visualization = {
    id: answerId,
    title: content.title,
    activities: [activity],
    view: { state: {} },
    revision: 1,
    updated_at: date,
    read_only: false,
    citations,
  };
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer], has_more: false } }));
  await page.route(`**/api/v1/chatrooms/${roomId}/visualizations?**`, (route) => route.fulfill({
    json: { items: [{ id: answerId, root_id: answerId, title: visual.title, created_at: date, versions: 1 }], has_more: false },
  }));
  await page.route(`**/api/v1/messages/${answerId}/visualization/versions`, (route) => route.fulfill({
    json: { items: [{ id: answerId, title: visual.title, parent_id: null, created_at: date }], has_more: false, chatroom_id: roomId },
  }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => {
    if (route.request().method() === "PATCH") {
      const body = route.request().postDataJSON();
      visual.view.state[body.activity_id] = body.state;
      visual.revision++;
      return route.fulfill({ json: { id: visual.id, revision: visual.revision, view: visual.view, updated_at: date } });
    }
    return route.fulfill({ json: visual });
  });
  return visual;
}

for (const [name, fixture] of [
  ["bar", "visual-bar.json"],
  ["line", "visual-line.json"],
  ["table", "visual-table.json"],
  ["passage", "visual-passage.json"],
  ["overview", "visual-overview.json"],
] as const) {
  for (const width of [390, 1440]) {
    test(`${name} visual renders cleanly without overflow at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme: width === 390 ? "dark" : "light", reducedMotion: "reduce" });
      const content = loadFixture(fixture);
      await savedVisual(page, content);
      await page.goto(`/chat/${roomId}`);
      const card = page.locator('[data-figure="vis-activity"]');
      await expect(card.locator("figcaption")).toContainText(content.title);
      if (name !== "table") {
        await expect(card.locator('[data-chart="echarts"] svg').first()).toBeVisible();
      } else {
        await expect(card.getByRole("table")).toBeVisible();
      }
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      expect(overflow).toBeLessThanOrEqual(1);
    });
  }
}

test("bar visual exposes Table/Cells toggle, CSV export and full-screen Expand", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const content = loadFixture("visual-bar.json");
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card).toHaveAttribute("data-figure-view", "chart");

  const controls = page.getByRole("group", { name: "Visual controls" });
  await expect(controls.getByRole("button")).toHaveText(["Table", "Categories", "Download", "Adjust", ""]);
  await expect(controls.getByRole("button").last()).toHaveAccessibleName("Expand visual");
  await controls.getByRole("button", { name: "Table" }).click();
  await expect(card).toHaveAttribute("data-figure-view", "table");
  await controls.getByRole("button", { name: "Cells" }).click();
  await expect(card.getByRole("table")).toContainText("I50");

  await controls.getByRole("button", { name: "Download", exact: true }).click();
  await expect(page.getByRole("menuitem")).toHaveText(["pdf", "img", "doc", "csv"]);
  const [csv] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("menuitem", { name: "csv", exact: true }).click(),
  ]);
  expect(csv.suggestedFilename()).toMatch(/\.csv$/);

  await controls.getByRole("button", { name: "Expand visual" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.locator('[data-figure="vis-activity"]')).toBeVisible();
  await dialog.getByRole("button", { name: "Close expanded view" }).click();
  await expect(dialog).toHaveCount(0);
});

test("passage bar visual shows page provenance and omits Cells toggle", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const content = loadFixture("visual-passage.json");
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card).toContainText("p. 12");
  await page.getByRole("group", { name: "Visual controls" }).getByRole("button", { name: "Table" }).click();
  await expect(page.getByRole("group", { name: "Visual controls" }).getByRole("button", { name: "Cells" })).toHaveCount(0);
});

test("compact overview renders KPIs, charts and capped table inline and expands cleanly to 2-column grid", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const content = loadFixture("visual-overview.json");
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card.locator("[data-kpi-row]")).toBeVisible();
  await expect(card.locator('[data-chart="echarts"] svg')).toHaveCount(2);
  await expect(card.getByRole("table").getByRole("row")).toHaveCount(11);
  await expect(card).toContainText("Shows 10 of 15 rows.");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByRole("button", { name: "Expand visual" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.locator('[data-chart="echarts"] svg')).toHaveCount(2);
  // Expanded side-by-side tiles keep titles and subtitles tightly stacked at the top.
  const barTile = dialog.locator("section").filter({ hasText: "2018/19 comparison by school type" });
  const heading = await barTile.locator("h3").boundingBox();
  const sub = await barTile.locator("div > span").first().boundingBox();
  expect(heading && sub ? sub.y - (heading.y + heading.height) : 999).toBeLessThanOrEqual(12);
});

test("narrow mobile bar chart preserves bar plot width and avoids x-axis tick collisions", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const content = loadFixture("visual-bar.json");
  if (content.blocks[0].kind === "bar") {
    content.blocks[0].categories[1].label = "State-funded secondary schools";
    content.blocks[0].categories[3].label = "State-funded primary schools";
  }
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const svg = page.locator('[data-figure="vis-activity"] [data-chart="echarts"] svg').first();
  await expect(svg).toBeVisible();
  const geometry = await svg.evaluate((el) => {
    const barWidths = [...el.querySelectorAll("path")].map((p) => p.getBoundingClientRect().width);
    const maxBar = Math.max(0, ...barWidths.filter((w) => w < 260));
    const ticks = [...el.querySelectorAll("text")]
      .filter((t) => /^\d+%$/.test((t.textContent ?? "").trim()))
      .map((t) => t.getBoundingClientRect())
      .sort((a, b) => a.x - b.x);
    let overlaps = 0;
    for (let i = 1; i < ticks.length; i++) {
      if (ticks[i].x < ticks[i - 1].x + ticks[i - 1].width - 1) overlaps++;
    }
    return { maxBar, tickCount: ticks.length, overlaps };
  });
  expect(geometry.maxBar).toBeGreaterThan(70);
  expect(geometry.tickCount).toBeGreaterThanOrEqual(2);
  expect(geometry.overlaps).toBe(0);
});
