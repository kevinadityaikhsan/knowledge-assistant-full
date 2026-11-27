import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import sharp from "sharp";
import type { ActivityMessage } from "@ag-ui/core";
import { mockApi, mockRooms } from "./fixtures";
import { answerId, date, room, roomId } from "./native-fixtures";
import type { TableFigure } from "../src/lib/figures";
import type { Message } from "../src/lib/types";
import type { ControlState, Visualization } from "../src/lib/visualizations";

// The table the API materializer lists for Darlington in Table 9, which an API test keeps current.
const figure: TableFigure = JSON.parse(readFileSync(join(__dirname, "figure-table.json"), "utf8"));
const citations = [{ n: 1, document_id: "workbook", filename: figure.source.document, page_start: 18, page_end: 18, worksheet: "Table 9", cell_range: "A1:AE193", snippet: "Verified SQL", document_status: "indexed" as const }];
const authorities = (count: number): TableFigure["rows"] => Array.from({ length: count }, (_, at) => ({
  row: 14 + at, text: [`Authority ${at + 1}`, String(1000 + at * 300), (12 - at).toFixed(1)], values: [null, 1000 + at * 300, 12 - at], cells: [null, `AD${14 + at}`, `AE${14 + at}`],
}));

async function savedTable(page: Page, content: TableFigure = figure, state: ControlState = {}) {
  const activity: ActivityMessage = { id: "table-activity", role: "activity", activityType: "knowledge-figure", content };
  const answer: Message = { id: answerId, chatroom_id: roomId, role: "assistant", content: "", created_at: date, status: "completed", visualization_id: answerId,
    visualization_root_id: answerId, user_message_id: "question", citations, parts: [{ type: "activity", id: activity.id }], usage: { cost_usd: 0.01, input_tokens: 1, output_tokens: 1 }, reasoning_effort: "low" };
  const visual: Visualization = { id: answerId, title: content.title, activities: [activity], view: { state: { [activity.id]: state } }, revision: 1, updated_at: date, read_only: false, citations };
  const patches: unknown[] = [];
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => {
    if (route.request().method() !== "PATCH") return route.fulfill({ json: visual });
    patches.push(route.request().postDataJSON());
    return route.fulfill({ json: { id: answerId, revision: 2, view: { state: {} }, updated_at: date } });
  });
  return patches;
}

for (const width of [390, 1440]) {
  for (const colorScheme of ["light", "dark"] as const) {
    test(`a table lists Darlington's values with their cells at ${width} px in ${colorScheme}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      await savedTable(page);
      await page.goto(`/chat/${roomId}`);
      const shown = page.locator('[data-figure="table-activity"]');
      await expect(shown.getByRole("row").nth(1)).toHaveText(/Darlington, cell D14\s*1,596, cell AD14\s*11\.1, cell AE14/);
      await expect(shown.locator("figcaption")).toContainText(`${figure.subtitle}`);
      await expect(shown.locator("figcaption")).toContainText("Table 9 · cells D14:AE14");
      // One row has no order to choose.
      await expect(shown.getByRole("columnheader").getByRole("button")).toHaveCount(0);
      // A label keeps its words whole, so Darlington stays on one line.
      const lines = await shown.locator("tbody th").evaluate((cell) => {
        const range = document.createRange();
        range.selectNodeContents(cell.firstChild!);
        return range.getClientRects().length;
      });
      expect(lines).toBe(1);
      const overflow = await shown.evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(overflow).toBeLessThanOrEqual(1);
    });
  }
}

test("a header sorts the rows and saves the order", async ({ page }) => {
  const patches = await savedTable(page, { ...figure, rows: authorities(3) });
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="table-activity"]');
  const header = shown.getByRole("columnheader").nth(1);
  await header.getByRole("button").click();
  await expect(header).toHaveAttribute("aria-sort", "ascending");
  await header.getByRole("button").click();
  await expect(header).toHaveAttribute("aria-sort", "descending");
  await expect(shown.getByRole("row").nth(1)).toContainText("Authority 3");
  await expect.poll(() => patches.at(-1)).toMatchObject({ activity_id: "table-activity", state: { sort: "1:desc" } });
});

test("the table copies as a formatted table and as columns, and the answer as text", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await savedTable(page);
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("button", { name: "Copy table" }).click();
  // The clipboard holds the table once its write settles.
  await expect(page.getByText("The table is copied.").first()).toBeVisible();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied.split("\n")[1]).toBe("Darlington\t1,596\t11.1");
  // A word processor pastes the HTML as a table with its header row and numbers aligned right.
  const html = await page.evaluate(async () => {
    const [item] = await navigator.clipboard.read();
    return (await item.getType("text/html")).text();
  });
  expect(html).toMatch(/<table[^>]*>/);
  expect(html).toMatch(/<th[^>]*text-align:\s*right[^>]*>Number of persistent absentees<\/th>/);
  expect(html).toMatch(/<td[^>]*text-align:\s*right[^>]*>1,596<\/td>/);
  await page.getByRole("button", { name: "Cells" }).click();
  await page.getByRole("button", { name: "Copy table" }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toContain("Darlington\tD14\t1,596\tAD14\t11.1\tAE14");
  await expect(page.getByRole("columnheader")).toHaveCount(3);
  await expect(page.locator('[data-figure="table-activity"] tbody th')).toHaveCount(1);
  await page.getByRole("button", { name: "Copy the answer" }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toContain("Darlington\t1,596\t11.1");
});

test("an eight-column table downloads whole from a phone", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const columns = [{ name: "Local authority", kind: "label" as const }, ...Array.from({ length: 7 }, (_, at) => ({ name: `Measure number ${at + 1} for 2018/19`, kind: "value" as const }))];
  const rows = authorities(5).map((row) => ({ ...row, text: [row.text[0], ...Array(7).fill("1,234,567")], values: [null, ...Array(7).fill(1234567)], cells: [null, ...Array.from({ length: 7 }, (_, at) => `${"BCDEFGH"[at]}${row.row}`)] }));
  await savedTable(page, { ...figure, columns, rows });
  await page.goto(`/chat/${roomId}`);
  const scroller = page.locator('[data-figure="table-activity"] .overflow-x-auto');
  const wide = await scroller.evaluate((node) => node.scrollWidth);
  expect(wide).toBeGreaterThan(390);
  await page.getByRole("button", { name: "Download", exact: true }).hover();
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: "img", exact: true }).click()]);
  const path = info.outputPath("table.png");
  await file.saveAs(path);
  expect((await sharp(path).metadata()).width).toBeGreaterThanOrEqual(wide);
});

for (const sort of ["-1:asc", ":asc", "", "9:desc", "1:sideways"]) {
  test(`a saved sort of "${sort}" keeps the result's order`, async ({ page }) => {
    await savedTable(page, { ...figure, rows: authorities(3) }, { sort });
    await page.goto(`/chat/${roomId}`);
    const shown = page.locator('[data-figure="table-activity"]');
    await expect(shown.getByRole("row").nth(1)).toContainText("Authority 1");
    await expect(shown.getByRole("columnheader").nth(1)).toHaveAttribute("aria-sort", "none");
  });
}

test("missing values stay last, and the copy follows the order shown", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const rows = authorities(3).map((row, at) => at === 1 ? { ...row, text: [row.text[0], "[formula result not cached]", row.text[2]], values: [null, null, row.values[2]], cells: [row.cells[0], null, row.cells[2]] } : row);
  await savedTable(page, { ...figure, rows }, { sort: "1:desc" });
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="table-activity"]');
  await expect(shown.getByRole("row").nth(3)).toContainText("Authority 2");
  await expect(shown.getByRole("row").nth(3)).toContainText("Missing");
  await page.getByRole("button", { name: "Copy table" }).click();
  // The clipboard holds the table once its write settles.
  await expect(page.getByText("The table is copied.").first()).toBeVisible();
  const copied = (await page.evaluate(() => navigator.clipboard.readText())).split("\n");
  expect(copied.slice(1).map((line) => line.split("\t")[0])).toEqual(["Authority 3", "Authority 1", "Authority 2"]);
  expect(copied[3]).toBe("Authority 2\tMissing\t11.0");
  // Descending clears to the result's order, and the next press sorts ascending.
  await shown.getByRole("columnheader").nth(1).getByRole("button").click();
  await shown.getByRole("columnheader").nth(1).getByRole("button").click();
  await expect(shown.getByRole("columnheader").nth(1)).toHaveAttribute("aria-sort", "ascending");
  await expect(shown.getByRole("row").nth(3)).toContainText("Authority 2");
});

test("a table downloads as a CSV that spreadsheets open as UTF-8", async ({ page }) => {
  await savedTable(page);
  await page.goto(`/chat/${roomId}`);
  await page.getByRole("button", { name: "Download", exact: true }).hover();
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: "csv", exact: true }).click()]);
  expect(file.suggestedFilename()).toMatch(/\.csv$/);
  const text = readFileSync(await file.path(), "utf8");
  expect(text.startsWith("\uFEFF")).toBe(true);
  expect(text.split("\r\n")[1]).toBe('Darlington,"1,596",11.1');
});
