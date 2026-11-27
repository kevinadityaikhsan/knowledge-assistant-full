import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { PDFDocument } from "pdf-lib";
import sharp from "sharp";
import type { ActivityMessage } from "@ag-ui/core";
import { mockApi, mockRooms } from "./fixtures";
import { answerId, date, room, roomId } from "./native-fixtures";
import type { BarFigure } from "../src/lib/figures";
import type { Message } from "../src/lib/types";
import type { Visualization } from "../src/lib/visualizations";

// The bar figure the API materializer produces for Table 1.1, which an API test keeps current.
const figure: BarFigure = JSON.parse(readFileSync(join(__dirname, "figure-bar.json"), "utf8"));
const activity: ActivityMessage = { id: "fig-activity", role: "activity", activityType: "knowledge-figure", content: figure };
const prose = "Special schools have the highest absence rate. [2]";
const citations = [{ n: 2, document_id: "workbook", filename: figure.source.document, page_start: 2, page_end: 2, worksheet: "Table 1.1", cell_range: "B10:I52", snippet: "Verified SQL over the native workbook", document_status: "indexed" as const }];

function savedAnswer(text = prose): Message {
  const parts: Message["parts"] = text ? [{ type: "text", id: "text", text }, { type: "activity", id: activity.id }] : [{ type: "activity", id: activity.id }];
  return { id: answerId, chatroom_id: roomId, role: "assistant", content: text, created_at: date, status: "completed", visualization_id: answerId, visualization_root_id: answerId,
    user_message_id: "question", citations, parts, usage: { cost_usd: 0.01, input_tokens: 100, output_tokens: 100 }, reasoning_effort: "low" };
}

async function savedFigure(page: Page, text = prose, readOnly = false) {
  await mockApi(page);
  await mockRooms(page, [room]);
  const visual: Visualization = { id: answerId, title: figure.title, activities: readOnly ? [] : [structuredClone(activity)], view: { state: {} }, revision: 1, updated_at: date, read_only: readOnly, citations };
  const patches: unknown[] = [];
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [savedAnswer(text)], has_more: false } }));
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
    test(`a saved bar figure shows the workbook's text at ${width} px in ${colorScheme}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      await savedFigure(page);
      await page.goto(`/chat/${roomId}`);
      const shown = page.locator(`[data-figure="${activity.id}"]`);
      await expect(shown.getByText(figure.title)).toBeVisible();
      await expect(shown.getByRole("list", { name: figure.title }).getByRole("listitem")).toHaveText([/State-funded primary schools\s*4\.0, cell I28/, /State-funded secondary schools\s*5\.5, cell I39/, /Special schools\s*10\.1, cell I50/]);
      await expect(shown.locator("figcaption")).toContainText(`Source [2] · ${figure.source.document} · Table 1.1 · cells I28:I50`);
      const svg = shown.locator('[data-chart="echarts"] svg');
      await expect(svg).toBeVisible();
      await expect(svg).toContainText("0");
      await expect(svg).toContainText("15");
      await expect(shown.locator("[data-insights]")).toContainText("6.1");
      await expect(shown.locator("[data-insights]")).toContainText("2.5x");
      await expect(shown.locator("[data-address]")).toHaveCount(0);
      const overflow = await shown.evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(overflow).toBeLessThanOrEqual(1);
    });
  }
}

test("sorting, the table view and cells save as settings, and cells show each value's address", async ({ page }) => {
  const patches = await savedFigure(page);
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator(`[data-figure="${activity.id}"]`);
  await page.getByRole("button", { name: "Largest first" }).click();
  await expect(shown.getByRole("list", { name: figure.title }).getByRole("listitem").first()).toContainText("Special schools");
  await page.getByRole("button", { name: "Table", exact: true }).click();
  const table = shown.getByRole("table");
  await expect(table.getByRole("row")).toHaveText([/School type/, /Special schools\s*10\.1, cell I50/, /State-funded secondary schools\s*5\.5, cell I39/, /State-funded primary schools\s*4\.0, cell I28/]);
  await expect(table.locator("td").first()).toHaveAttribute("title", "Table 1.1 I50");
  await expect(table.locator("[data-address]")).toHaveCount(0);
  await page.getByRole("button", { name: "Cells" }).click();
  await expect(table.locator("[data-address]")).toHaveText(["I50", "I39", "I28"].map((cell) => `, cell ${cell}`));
  await expect.poll(() => patches.length).toBe(3);
  expect(patches.at(-1)).toMatchObject({ activity_id: activity.id, state: { sort: "largest", view: "table", cells: true } });
});

test("the reader chooses the categories shown, which save as a setting and keep at least one", async ({ page }) => {
  const patches = await savedFigure(page);
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator(`[data-figure="${activity.id}"]`);
  await page.getByRole("button", { name: "Categories" }).click();
  await page.getByRole("menuitemcheckbox", { name: "State-funded secondary schools" }).click();
  await page.getByRole("menuitemcheckbox", { name: "Special schools" }).click();
  await expect(page.getByRole("menuitemcheckbox", { name: "State-funded primary schools" })).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(shown.getByRole("list", { name: figure.title }).getByRole("listitem")).toHaveText([/State-funded primary schools\s*4\.0/]);
  await expect(shown).toContainText("Shows 1 of 3 categories.");
  await expect.poll(() => patches.at(-1)).toMatchObject({ activity_id: activity.id, state: { rows: "28" } });
});

test("an edit's chosen categories show until the reader changes them", async ({ page }) => {
  activity.content = { ...figure, selected: [50] };
  try {
    await savedFigure(page);
    await page.goto(`/chat/${roomId}`);
    const shown = page.locator(`[data-figure="${activity.id}"]`);
    await expect(shown.getByRole("list", { name: figure.title }).getByRole("listitem")).toHaveText([/Special schools\s*10\.1/]);
    await expect(shown).toContainText("Shows 1 of 3 categories.");
  } finally {
    activity.content = figure;
  }
});

test("a bar figure shows a verified headline, unit cue, highlight and dashed baseline", async ({ page }) => {
  activity.content = {
    ...figure,
    headline: "Special schools lead at 10.1%, 2.5x primary schools",
    unit: "%",
    highlight: "Special schools",
    baseline: "State-funded secondary schools",
    insights: {
      ...figure.insights,
      baseline_label: "State-funded secondary schools",
      baseline_value: 5.4899,
      baseline_shown: "5.5",
    },
  };
  try {
    await savedFigure(page);
    await page.goto(`/chat/${roomId}`);
    const shown = page.locator(`[data-figure="${activity.id}"]`);
    await expect(shown.locator("figcaption")).toContainText("Special schools lead at 10.1%, 2.5x primary schools");
    await expect(shown.locator("figcaption")).toContainText("Unit: %");
    await expect(shown.locator("[data-insights]")).toContainText("Baseline");
    await expect(shown.locator('[data-chart="echarts"] svg')).toContainText("5.5");
  } finally {
    activity.content = figure;
  }
});

test("a multi-series bar hides its chart legend in the table view", async ({ page }) => {
  const second = { ...figure.series[0], name: "Authorised absence, 2018/19" };
  activity.content = { ...figure, series: [figure.series[0], second] };
  try {
    await savedFigure(page);
    await page.goto(`/chat/${roomId}`);
    const shown = page.locator(`[data-figure="${activity.id}"]`);
    await expect(shown.getByRole("list", { name: "Series" })).toBeVisible();
    await page.getByRole("button", { name: "Table", exact: true }).click();
    await expect(shown.getByRole("list", { name: "Series" })).toHaveCount(0);
  } finally {
    activity.content = figure;
  }
});

test("a figure's saved settings show when its answer loads", async ({ page }) => {
  activity.content = figure;
  await savedFigure(page);
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: {
    id: answerId, title: figure.title, activities: [structuredClone(activity)], view: { state: { [activity.id]: { view: "table", sort: "largest" } } },
    revision: 1, updated_at: date, read_only: false, citations } }));
  await page.goto(`/chat/${roomId}`);
  const table = page.locator(`[data-figure="${activity.id}"]`).getByRole("table");
  await expect(table.getByRole("row").nth(1)).toContainText("Special schools");
});

test("the figure downloads as a readable PNG of the figure alone", async ({ page }, info) => {
  await savedFigure(page);
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("button", { name: "Download", exact: true }).hover();
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: "img", exact: true }).click()]);
  expect(file.suggestedFilename()).toBe(`${figure.title.replace(/[^\p{L}\p{N} -]+/gu, " ").slice(0, 80).trim()}.png`);
  const path = info.outputPath(file.suggestedFilename());
  await file.saveAs(path);
  const image = await sharp(path).metadata();
  expect(image.format).toBe("png");
  expect(image.width).toBeGreaterThan(300);
});

test("the figure downloads as a PDF and a Word document under its title", async ({ page }, info) => {
  await savedFigure(page);
  await page.goto(`/chat/${roomId}`);
  const name = figure.title.replace(/[^\p{L}\p{N} -]+/gu, " ").slice(0, 80).trim();
  for (const [item, format] of [["pdf", "pdf"], ["doc", "docx"]]) {
    await page.getByRole("button", { name: "Download", exact: true }).hover();
    const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: item, exact: true }).click()]);
    expect(file.suggestedFilename()).toBe(`${name}.${format}`);
    const path = info.outputPath(file.suggestedFilename());
    await file.saveAs(path);
    const saved = await readFile(path);
    if (format === "pdf") {
      const pdf = await PDFDocument.load(saved);
      expect([pdf.getTitle(), pdf.getPageCount()]).toEqual([figure.title, 1]);
    } else {
      expect(saved.subarray(0, 2).toString()).toBe("PK");
      expect(saved.includes(Buffer.from("word/media/"))).toBe(true);
    }
  }
});

test("a figure-only answer lists the figure's source and opens its preview", async ({ page }) => {
  await savedFigure(page, "");
  await page.goto(`/chat/${roomId}`);
  await expect(page.locator(`[data-figure="${activity.id}"]`).getByText(figure.title)).toBeVisible();
  const sources = page.getByRole("group", { name: "Sources" });
  await expect(sources.getByRole("button")).toHaveText([/2\s*Pupil absence tables/]);
});

test("a figure-only answer whose evidence changed lists its sources as a summary", async ({ page }) => {
  await savedFigure(page, "", true);
  await page.goto(`/chat/${roomId}`);
  await expect(page.getByText("This saved view is available as a source summary.")).toBeVisible();
  await expect(page.getByRole("group", { name: "Sources" }).getByRole("button")).toHaveText([/2\s*Pupil absence tables/]);
});

test("the figure's controls work from the keyboard and its text zooms without overflow", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const patches = await savedFigure(page);
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator(`[data-figure="${activity.id}"]`);
  await expect(shown.getByText(figure.title)).toBeVisible();
  await page.getByRole("button", { name: "Largest first" }).focus();
  await page.keyboard.press("Enter");
  await expect(shown.getByRole("list", { name: figure.title }).getByRole("listitem").first()).toContainText("Special schools");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(shown.getByRole("table")).toBeVisible();
  await expect.poll(() => patches.length).toBe(2);
  await page.evaluate(() => { document.documentElement.style.fontSize = "200%"; });
  const overflow = await shown.evaluate((element) => element.scrollWidth - element.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
});

test("a live figure-only answer lists the figure's source once the run commits it", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", figure, figureOnly: true, citations } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("textbox", { name: "Your question" }).fill("Chart absence by school type");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(`[data-figure="${activity.id}"]`).getByText(figure.title)).toBeVisible();
  await expect(page.locator("[data-answer]").last().getByRole("group", { name: "Sources" }).getByRole("button")).toHaveText([/2\s*Pupil absence tables/]);
});

test("a live figure holds its place, fills after the run commits it, and needs no acknowledgment", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", figure, gated: true } });
  await mockApi(page);
  await page.unroute("**/api/copilotkit");
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("textbox", { name: "Your question" }).fill("Compare absence by school type");
  await page.getByRole("button", { name: "Send question" }).click();
  const drawing = page.getByRole("status").filter({ hasText: "Drawing the figure" });
  await expect(drawing).toBeVisible();
  const order = async () => page.locator("[data-answer]").last().evaluate((answer) => {
    const before = answer.querySelector("p")?.textContent ?? "";
    const marks = [...answer.querySelectorAll("p, [role=status], figure")].map((node) => node.tagName === "FIGURE" || node.textContent?.includes("Drawing the figure") ? "figure" : node.textContent ?? "");
    return { before, marks: marks.filter((mark) => mark === "figure" || mark.includes("highest") || mark.includes("lowest")) };
  });
  await expect.poll(async () => (await order()).marks.map((mark) => mark === "figure" ? "figure" : mark.includes("highest") ? "before" : "after")).toEqual(["before", "figure", "after"]);
  await request.post(`http://127.0.0.1:3180/fixture/${roomId}`);
  await expect(page.locator(`[data-figure="${activity.id}"]`).getByText(figure.title)).toBeVisible();
  await expect(drawing).toHaveCount(0);
  const status = await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json();
  expect(status.runs).toHaveLength(1);
  expect(status.runs[0].forwardedProps.renderers).toEqual(["knowledge-figure"]);
});

test("bar lenses switch between actual values, percentage share and baseline spread", async ({ page }) => {
  activity.content = { ...figure, baseline: "State-funded secondary schools" };
  try {
    const patches = await savedFigure(page);
    await page.goto(`/chat/${roomId}`);
    const shown = page.locator(`[data-figure="${activity.id}"]`);
    const lenses = shown.locator("[data-lens]");
    await expect(lenses).toBeVisible();
    await lenses.getByRole("button", { name: "% Share" }).click();
    await expect(lenses.getByRole("button", { name: "% Share" })).toHaveAttribute("aria-pressed", "true");
    await expect(shown.locator('[data-chart="echarts"] svg')).toContainText("%");
    await expect(shown.locator('[data-chart="echarts"] svg')).toContainText("71.5%");
    await lenses.getByRole("button", { name: "vs Baseline" }).click();
    await expect(lenses.getByRole("button", { name: "vs Baseline" })).toHaveAttribute("aria-pressed", "true");
    await expect(shown.locator('[data-chart="echarts"] svg')).toContainText("-1.5");
    await expect(shown.locator('[data-chart="echarts"] svg')).toContainText("+4.6");
    await expect.poll(() => patches.at(-1)).toMatchObject({ activity_id: activity.id, state: { lens: "baseline" } });
  } finally {
    activity.content = figure;
  }
});

test("clicking a bar row opens contextual drill-down actions and sends a follow-up", async ({ page, request }) => {
  await request.post("http://127.0.0.1:3180/fixture", { data: { threadId: roomId, owner: "admin", figure } });
  await savedFigure(page);
  await page.unroute("**/api/copilotkit");
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator(`[data-figure="${activity.id}"]`);
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await shown.getByRole("row", { name: /Special schools/ }).click();
  const bar = shown.locator("[data-drilldown]");
  await expect(bar).toBeVisible();
  await expect(bar).toContainText("Special schools");
  await bar.getByRole("button", { name: "Show trend" }).click();
  await expect(bar).toHaveCount(0);
  await expect.poll(async () => (await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json()).runs.length).toBe(1);
  const status = await (await request.get(`http://127.0.0.1:3180/fixture/${roomId}`)).json();
  expect(status.runs[0].forwardedProps.visualization_requested).toBe(true);
  expect(status.runs[0].forwardedProps.visualization_id).toBeNull();
});

test.afterEach(async ({ request }) => {
  await request.post("/api/copilotkit", { headers: { Authorization: "Bearer fixture" }, data: { method: "agent/stop", params: { agentId: "default", threadId: roomId } } });
});
