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

const FIXTURES = ["visual-bar.json", "visual-line.json", "visual-table.json", "visual-passage.json", "visual-overview.json"];

for (const fixture of FIXTURES) {
  for (const [width, colorScheme] of [[390, "dark"], [1440, "light"], [1440, "dark"]] as const) {
    test(`${fixture} draws its chart and caption line only, without overflow, at ${width}px in ${colorScheme}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      const content = loadFixture(fixture);
      await savedVisual(page, content);
      await page.goto(`/chat/${roomId}`);
      const card = page.locator('[data-figure="vis-activity"]');
      await expect(card).toHaveAccessibleName(content.title);
      for (const { spec } of content.views) {
        if (spec.form === "table") await expect(card.getByRole("table")).toBeVisible();
        else if (spec.form !== "tile") await expect(card.locator('[data-chart="echarts"] svg').first()).toBeVisible();
        await expect(card.getByText(spec.caption.measure).filter({ visible: true }).first()).toBeVisible();
      }
      // The answer above the card says what it shows, so the card shows no title.
      const titled = await card.getByText(content.title, { exact: true }).evaluateAll((nodes) => nodes.filter((node) => node.getBoundingClientRect().width > 1).length);
      if (content.views.length === 1) expect(titled).toBe(0);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      expect(overflow).toBeLessThanOrEqual(1);
      const inner = await card.evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(inner).toBeLessThanOrEqual(1);
    });
  }
}

test("a bar answer keeps its actions one hover away and opens a larger view with cells and the query", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const content = loadFixture("visual-bar.json");
  await savedVisual(page, content);
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  const controls = page.getByRole("group", { name: "Visual controls" });
  await expect(controls).toHaveCSS("opacity", "0");
  await card.hover();
  await expect(controls).toHaveCSS("opacity", "1");
  await expect(controls.getByRole("button")).toHaveText(["Table", "Copy", "Download", ""]);
  await expect(card).toContainText("Overall absence (%), 2018/19Source: [1] Table 1.1");
  await controls.getByRole("button", { name: "Table" }).click();
  await expect(card).toHaveAttribute("data-figure-view", "table");
  await expect(card.getByRole("table")).toContainText("Special schools");
  await expect(card.getByRole("table")).not.toContainText("I50");
  await controls.getByRole("button", { name: "Download", exact: true }).click();
  await expect(page.getByRole("menuitem")).toHaveText(["PNG", "PDF", "Word", "CSV"]);
  const [csv] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: "CSV" }).click()]);
  expect(csv.suggestedFilename()).toBe("Overall absence by school type 2018 19.csv");
  await controls.getByRole("button", { name: "Expand visual" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Table" }).click();
  await expect(dialog.getByRole("table")).toContainText("I50");
  await dialog.getByText("Query").click();
  await expect(dialog.locator("pre")).toContainText("value_2018_19");
  await expect(dialog).toContainText("[1] Absence.xlsx, Table 1.1");
});

test("a bar answer reads by keyboard and describes its facts", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await savedVisual(page, loadFixture("visual-bar.json"));
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card).toHaveAccessibleDescription(/largest: Special schools/);
  const chart = card.locator('[data-chart="echarts"]');
  await chart.focus();
  await page.keyboard.press("ArrowDown");
  await expect(page.getByText("cell I50")).toBeVisible();
});

test("a trend whose lines end close together names them in its legend, the total as a dashed key", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await savedVisual(page, loadFixture("visual-line.json"));
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  await expect(card.getByRole("list", { name: "Legend" }).getByRole("listitem")).toHaveText([
    "State-funded primary schools", "State-funded secondary schools", "Special schools", "Total",
  ]);
  await expect(card.locator('[data-chart="echarts"] svg').getByText("Special schools 10.1")).toHaveCount(0);
  await expect(card).toContainText("Overall absence rate (%), 2014/15 to 2018/19Source: [1] Table 1.1");
});

test("an overview sets its views two to a row from 700 px of card and stacks them below", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await savedVisual(page, loadFixture("visual-overview.json"));
  await page.goto(`/chat/${roomId}`);
  const card = page.locator('[data-figure="vis-activity"]');
  const sections = card.locator("section");
  await expect(sections).toHaveCount(2);
  await expect(sections.nth(0)).toContainText("-0.1 percentage points vs 2017/18");
  await expect(sections.nth(0).getByRole("heading")).toHaveText("Special schools miss 10.1% of sessions");
  const width = (await card.boundingBox())!.width;
  const [top, below] = [await sections.nth(0).boundingBox(), await sections.nth(1).boundingBox()];
  expect(width).toBeGreaterThanOrEqual(700);
  expect(Math.abs(top!.y - below!.y)).toBeLessThan(2);
  const answer = page.locator("[data-answer]").first();
  expect((await answer.boundingBox())!.height).toBeLessThan(await page.locator("[data-conversation-scroll]").evaluate((node) => node.clientHeight));
  await card.hover();
  await page.getByRole("button", { name: "Expand visual" }).click();
  const shown = page.getByRole("dialog").locator("section");
  await expect(shown).toHaveCount(2);
  // The dialog moves while it opens, so both tops are read at one instant.
  const [left, right] = await shown.evaluateAll((views) => views.map((view) => view.getBoundingClientRect().top));
  expect(Math.abs(left - right)).toBeLessThan(2);
});

test("a passage visual's caption names its page", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await savedVisual(page, loadFixture("visual-passage.json"));
  await page.goto(`/chat/${roomId}`);
  await expect(page.locator('[data-figure="vis-activity"]')).toContainText("Share of wafer sales (%), 2017 to 2019Source: [1] p. 1");
});
