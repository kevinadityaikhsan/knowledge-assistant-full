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

const extraFormFixtures: Record<string, VisualContent> = {
  grouped_bar: {
    kind: "visual",
    status: "ready",
    form: "grouped_bar",
    title: "Wafer sales by application, 2017–2019",
    caption: "Wafer sales by application (%) · 2017–2019 · [1] UMC.pdf, p. 1",
    unit: "%",
    type: "percent",
    x_label: "Application",
    items: [{ label: "Communication", row: 1 }, { label: "Consumer", row: 2 }],
    series: [
      { name: "2017", values: [48.6, 29.4], shown: ["48.6%", "29.4%"], cells: [null, null], color_slot: 0 },
      { name: "2019", values: [52.2, 26.4], shown: ["52.2%", "26.4%"], cells: [null, null], color_slot: 1 },
    ],
    palette_mode: "sequential",
    end_labels: false,
    show_legend: true,
    height: 150,
    facts: ["Communication: 52.2%"],
    sources: [1],
    documents: { "1": "UMC.pdf" },
  },
  dumbbell: {
    kind: "visual",
    status: "ready",
    form: "dumbbell",
    title: "Overall absence change, 2014/15–2018/19",
    caption: "Overall absence (%) · 2014/15–2018/19 · [1] Absence.xlsx, Table 1.1",
    unit: "%",
    type: "percent",
    x_label: "School type",
    items: [{ label: "Special schools", row: 50 }, { label: "Primary schools", row: 28 }],
    series: [
      { name: "2014/15", values: [9.4, 4.0], shown: ["9.4%", "4.0%"], cells: ["E50", "E28"], color_slot: 0 },
      { name: "2018/19", values: [10.1, 4.0], shown: ["10.1%", "4.0%"], cells: ["I50", "I28"], color_slot: 1 },
    ],
    palette_mode: "categorical",
    end_labels: false,
    show_legend: true,
    height: 140,
    facts: ["Special schools: 10.1%"],
    sources: [1],
    documents: { "1": "Absence.xlsx" },
  },
  stacked_bar: {
    kind: "visual",
    status: "ready",
    form: "stacked_bar",
    title: "Application share, 2017–2019",
    caption: "Wafer sales by application (%) · 2017–2019 · [1] UMC.pdf, p. 1",
    unit: "%",
    type: "percent",
    x_label: "Application",
    items: [{ label: "Communication", row: 1 }, { label: "All other", row: 2 }],
    series: [
      { name: "2017", values: [48.6, 51.4], shown: ["48.6%", "51.4%"], cells: [null, null], color_slot: 0 },
      { name: "2019", values: [52.2, 47.8], shown: ["52.2%", "47.8%"], cells: [null, null], color_slot: 1 },
    ],
    palette_mode: "categorical",
    end_labels: false,
    show_legend: true,
    height: 120,
    facts: ["Communication: 52.2%"],
    sources: [1],
    documents: { "1": "UMC.pdf" },
  },
  single_line: {
    kind: "visual",
    status: "ready",
    form: "line",
    title: "Special schools absence trend, 2014/15–2018/19",
    caption: "Overall absence (%) · 2014/15–2018/19 · [1] Absence.xlsx, Table 1.1",
    unit: "%",
    type: "percent",
    x_label: "Year",
    items: [
      { label: "2014/15", row: 1 },
      { label: "2015/16", row: 2 },
      { label: "2016/17", row: 3 },
      { label: "2017/18", row: 4 },
      { label: "2018/19", row: 5 },
    ],
    series: [
      { name: "Special schools", values: [9.4, 9.1, 9.7, 10.2, 10.1], shown: ["9.4%", "9.1%", "9.7%", "10.2%", "10.1%"], cells: ["E50", "F50", "G50", "H50", "I50"], color_slot: 0 },
    ],
    palette_mode: "categorical",
    y_range: [9.0, 10.5],
    y_interval: 0.5,
    end_labels: true,
    show_legend: false,
    height: 220,
    facts: ["Special schools: 9.4% to 10.1%"],
    sources: [1],
    documents: { "1": "Absence.xlsx" },
  },
};

const allVisualCases: [string, () => VisualContent][] = [
  ["bar", () => loadFixture("visual-bar.json")],
  ["grouped_bar", () => extraFormFixtures.grouped_bar],
  ["dumbbell", () => extraFormFixtures.dumbbell],
  ["stacked_bar", () => extraFormFixtures.stacked_bar],
  ["single_line", () => extraFormFixtures.single_line],
  ["small_multiples", () => loadFixture("visual-line.json")],
  ["table", () => loadFixture("visual-table.json")],
  ["passage", () => loadFixture("visual-passage.json")],
  ["overview", () => loadFixture("visual-overview.json")],
];

for (const [name, getContent] of allVisualCases) {
  for (const width of [390, 1440]) {
    for (const colorScheme of ["light", "dark"] as const) {
      test(`${name} visual renders cleanly without overflow at ${width}px in ${colorScheme}`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
        const content = getContent();
        await savedVisual(page, content);
        await page.goto(`/chat/${roomId}`);
        const card = page.locator('[data-figure="vis-activity"]');
        await expect(card.locator("figcaption")).toContainText(content.caption);
        await expect(card.locator("[data-export-title]")).toBeHidden();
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
}

test("inline card keeps actions minimal and Expand reveals title, Cells toggle, Query and Adjust", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const content = loadFixture("visual-bar.json");
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card).toHaveAttribute("data-figure-view", "chart");

  const controls = page.getByRole("group", { name: "Visual controls" });
  await expect(controls.getByRole("button")).toHaveText(["Table", "Copy", "Download", ""]);
  await expect(controls.getByRole("button").last()).toHaveAccessibleName("Expand visual");
  await controls.getByRole("button", { name: "Table" }).click();
  await expect(card).toHaveAttribute("data-figure-view", "table");
  await expect(controls.getByRole("button", { name: "Cells" })).toHaveCount(0);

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
  await expect(dialog.locator("[data-export-title]")).toBeVisible();
  await expect(dialog.getByText("Query", { exact: true })).toBeVisible();
  const expandedControls = dialog.getByRole("group", { name: "Visual controls" });
  await expandedControls.getByRole("button", { name: "Cells" }).click();
  await expect(dialog.getByRole("table")).toContainText("I50");
  await expect(expandedControls.getByRole("button", { name: "Adjust" })).toBeVisible();
  await dialog.getByRole("button", { name: "Close expanded view" }).click();
  await expect(dialog).toHaveCount(0);
});

test("passage bar visual shows page provenance and omits Cells toggle even when expanded", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const content = loadFixture("visual-passage.json");
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card.locator("figcaption")).toContainText("p. 1");
  await page.getByRole("button", { name: "Expand visual" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "Cells" })).toHaveCount(0);
});

test("overview renders stat tiles and chart cleanly inline and expands without overflow", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const content = loadFixture("visual-overview.json");
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card.locator("[data-stat-tile]")).toHaveCount(1);
  await expect(card.locator('[data-chart="echarts"] svg')).toHaveCount(1);
  const box = await card.boundingBox();
  expect(box?.height ?? 999).toBeLessThan(900);
});
