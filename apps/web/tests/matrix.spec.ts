import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ActivityMessage } from "@ag-ui/core";
import { mockApi, mockRooms } from "./fixtures";
import { answerId, date, room, roomId } from "./native-fixtures";
import type { MatrixBlock, MatrixSpec, VisualContent } from "../src/lib/figures";
import type { Message } from "../src/lib/types";
import type { Visualization } from "../src/lib/visualizations";

// The policy matrix CompareClauses produces from pages 7 and 8, kept current by test_matrix.py.
const visualContent = JSON.parse(readFileSync(join(__dirname, "figure-matrix.json"), "utf8")) as VisualContent & MatrixSpec;
const matrixBlock: MatrixBlock = visualContent.matrix;
const document = "School attendance responsibilities - August 2024.pdf";
const citations = [1, 2].map((n) => ({ n, document_id: "guidance", filename: document, page_start: 6 + n, page_end: 6 + n, snippet: "Duties by actor", document_status: "indexed" as const }));

async function savedMatrix(page: import("@playwright/test").Page, content: VisualContent = visualContent) {
  const activity: ActivityMessage = { id: "mx-activity", role: "activity", activityType: "knowledge-figure", content };
  const answer: Message = { id: answerId, chatroom_id: roomId, role: "assistant", content: "", created_at: date, status: "completed", visualization_id: answerId,
    visualization_root_id: answerId, user_message_id: "question", citations, parts: [{ type: "activity", id: activity.id }], usage: { cost_usd: 0.01, input_tokens: 1, output_tokens: 1 }, reasoning_effort: "low" };
  const visual: Visualization = { id: answerId, title: content.title, activities: [activity], view: { state: {} }, revision: 1, updated_at: date, read_only: false, citations };
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
}

function withBlock(patch: Partial<MatrixBlock>, caption?: string): VisualContent {
  return { ...visualContent, caption: caption ?? visualContent.caption, matrix: { ...matrixBlock, ...patch } };
}

for (const width of [390, 1440]) {
  for (const colorScheme of ["light", "dark"] as const) {
    test(`a compact 2x2 policy matrix renders cleanly with zero filter clutter at ${width} px in ${colorScheme}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      await savedMatrix(page);
      await page.goto(`/chat/${roomId}`);
      const shown = page.locator('[data-figure="mx-activity"]');
      await expect(shown.locator("figcaption")).toContainText(`[1] [2] ${document}`);
      await expect(shown.locator("[data-matrix-mode]")).toHaveCount(0);
      await expect(shown.getByText("Agree a joint approach for all severely absent pupils with the local authority.").filter({ visible: true })).toBeVisible();
      await expect(shown.getByText("Severely absent pupils · Schools are expected to · [2], p. 8").filter({ visible: true }).first()).toBeVisible();
      const overflow = await shown.evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(overflow).toBeLessThanOrEqual(1);
      await expect(page.getByRole("group", { name: "Sources" }).getByRole("button")).toHaveCount(2);
    });
  }
}

test("a cell without a verified clause says so", async ({ page }) => {
  const cells = matrixBlock.cells.map((row, at) => row.map((cell, column) => at === 1 && column === 1 ? { points: [] } : cell));
  await savedMatrix(page, withBlock({ cells }, `${visualContent.caption} · 1 of 4 cells: not verified from the selected passages.`));
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="mx-activity"]');
  await expect(shown.getByRole("table").getByText("Not verified from the selected passages")).toBeVisible();
  await expect(shown).toContainText("1 of 4 cells: not verified from the selected passages.");
});

test("a cell with several points lists them with their shared source once", async ({ page }) => {
  const [first] = matrixBlock.cells[0][0].points;
  const extra = { ...first, text: "Where support is not working, work with the local authority on legal intervention." };
  const cells = matrixBlock.cells.map((row, at) => row.map((cell, column) => at === 0 && column === 0 ? { points: [first, extra] } : cell));
  await savedMatrix(page, withBlock({ cells }));
  await page.goto(`/chat/${roomId}`);
  const cell = page.locator('[data-figure="mx-activity"]').getByRole("table").getByRole("row").nth(1).getByRole("cell").first();
  await expect(cell.getByRole("listitem")).toHaveCount(2);
  await expect(cell.getByText("Persistently absent pupils · Schools are expected to · [1], p. 7")).toHaveCount(1);
});

test("a dense policy matrix offers scannable mode, full-clause expansion and live keyword filtering", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const shortQuote = "agree a joint formalised attendance plan for all severely absent pupils";
  const longText = `Work closely with the local authority and external support agencies to ${shortQuote} whose absence remains unresolved.`;
  const denseCells = matrixBlock.cells.map((row) =>
    row.map((cell) => ({
      points: [
        { ...cell.points[0], text: longText, quote: shortQuote },
        { ...cell.points[0], text: "Review attendance barriers regularly with families and school leaders." },
      ],
    })),
  );
  await savedMatrix(page, withBlock({ cells: denseCells }));
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="mx-activity"]');
  await expect(shown.locator("[data-matrix-mode]").getByRole("button", { name: "Scannable" })).toHaveAttribute("aria-pressed", "true");
  await expect(shown.getByText(shortQuote).filter({ visible: true }).first()).toBeVisible();
  const expand = shown.getByRole("button", { name: "Full clause" }).first();
  await expect(expand).toBeVisible();
  await expand.click();
  await expect(shown.getByText(longText).filter({ visible: true }).first()).toBeVisible();
  await shown.locator("[data-matrix-mode]").getByRole("button", { name: "Verbatim" }).click();
  await expect(shown.getByRole("button", { name: "Full clause" })).toHaveCount(0);

  const filter = shown.getByRole("textbox", { name: "Filter clauses" });
  await filter.fill("severely");
  await expect(shown.locator("mark").first()).toHaveText(/severely/i);
  await shown.getByRole("button", { name: "Clear filter" }).click();
  await expect(shown.locator("mark")).toHaveCount(0);
});
