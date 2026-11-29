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
    filename: content.views[0]?.caption.match(/\[\d+\] ([^,]+)/)?.[1] ?? "Document",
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
  ["bar", "visual-bar.json"], ["line", "visual-line.json"], ["table", "visual-table.json"],
  ["passage", "visual-passage.json"], ["overview", "visual-overview.json"], ["matrix", "figure-matrix.json"],
  ["dumbbell", "visual-passage.json"], ["stacked-bar", "visual-passage.json"],
  ["small-multiples", "visual-line.json"],
] as const) {
  for (const width of [390, 1440]) {
    for (const colorScheme of ["light", "dark"] as const) {
      test(`${name} renders at ${width}px in ${colorScheme}`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
        const content = loadFixture(fixture);
        const view = content.views[0];
        if (view.form === "grouped-bar" && (name === "dumbbell" || name === "stacked-bar")) {
          view.form = name;
          if (name === "dumbbell") view.series = view.series.slice(0, 2);
        }
        if (view.form === "line" && name === "small-multiples") {
          view.form = name;
          view.series = view.series.map((line) => ({ ...line, axis: view.axis }));
        }
        await savedVisual(page, content);
        await page.goto(`/chat/${roomId}`);
        const card = page.getByRole("figure", { name: content.title });
        await expect(card).toBeVisible();
        await expect(card.locator("[data-figure-caption]").first()).toBeVisible();
        if (name === "table" || name === "matrix") {
          await expect(card.getByRole("table")).toBeVisible();
        } else {
          await expect(card.locator('[data-chart="echarts"] svg').first()).toBeVisible();
        }
        expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
      });
    }
  }
}

test("keyboard reading, table view, CSV and expanded workbook evidence", async ({ page }) => {
  const content = loadFixture("visual-bar.json");
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card).toBeVisible();
  const chart = card.getByRole("img");
  await chart.focus();
  await page.keyboard.press("Home");
  await expect(card.locator("[aria-live]")).toContainText("Special schools");
  const controls = page.getByRole("group", { name: "Visual controls" });
  await controls.getByRole("button", { name: "Table", exact: true }).focus();
  await controls.getByRole("button", { name: "Table", exact: true }).press("Enter");
  await expect(card).toHaveAttribute("data-figure-view", "table");
  await expect(card.getByRole("table")).toContainText("10.1");
  await expect(card.getByRole("table")).not.toContainText("I50");
  await controls.getByRole("button", { name: "Download", exact: true }).click();
  const [csv] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("menuitem", { name: "csv", exact: true }).click(),
  ]);
  expect(csv.suggestedFilename()).toMatch(/\.csv$/);
  await controls.getByRole("button", { name: "Expand visual" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("table")).toContainText("I50");
  await dialog.getByText("Query", { exact: true }).click();
  await expect(dialog.getByText(/SELECT _row/)).toBeVisible();
  await dialog.getByRole("button", { name: "Close expanded view" }).click();
  await expect(dialog).toHaveCount(0);
});

test("a breakdown table keeps the cited whole with its components", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const content = loadFixture("visual-bar.json");
  const view = content.views[0];
  if (view.form === "matrix") throw new Error("Expected a numerical fixture");
  view.items = ["Authorised absence", "Unauthorised absence"];
  view.item_cells = ["D51", "D52"];
  view.series[0].points = [
    { value: 7.8, shown: "7.8", cell: "I51", emphasis: false },
    { value: 2.3, shown: "2.3", cell: "I52", emphasis: false },
  ];
  view.reference = {
    name: "Overall absence", shown: "10.1", value: 10.1, labels: ["Overall absence"],
    cell: "I50", item_cell: "D50",
  };
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.getByRole("figure", { name: content.title });
  await expect.poll(async () => (await card.locator("svg text").allTextContents()).join(" ")).toMatch(/Unauthorised\s*absence/);
  const controls = page.getByRole("group", { name: "Visual controls" });
  await controls.getByRole("button", { name: "Table", exact: true }).press("Enter");
  await expect(card.getByRole("row", { name: "Overall absence 10.1" })).toBeVisible();
  await expect(card.getByRole("row", { name: "Authorised absence 7.8", exact: true })).toBeVisible();
  await controls.getByRole("button", { name: "Expand visual" }).click();
  await expect(page.getByRole("dialog").getByRole("row", { name: /Overall absence D50 10.1 I50/ })).toBeVisible();
});

test("the policy matrix renders verified clauses with source numbers", async ({ page }) => {
  const content = loadFixture("figure-matrix.json");
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card.getByRole("table")).toContainText("Agree a joint approach for all severely absent pupils");
  await expect(card.getByRole("table")).toContainText("[2]");
});

test("a long table shows its first twelve rows and reveals the rest on demand", async ({ page }) => {
  const content = loadFixture("visual-table.json");
  const view = content.views[0];
  if (view.form !== "table") throw new Error("Expected a table in the fixture.");
  view.items = Array.from({ length: 15 }, (_, at) => `Item ${at + 1}`);
  view.series = view.series.map((line) => ({ ...line, points: view.items.map(() => line.points[0]) }));
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card.getByRole("row")).toHaveCount(13);
  await card.getByRole("button", { name: "Show 3 more rows" }).click();
  await expect(card.getByRole("row")).toHaveCount(16);
});
