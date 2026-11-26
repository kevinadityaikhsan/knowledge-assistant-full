import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ActivityMessage } from "@ag-ui/core";
import { mockApi, mockRooms } from "./fixtures";
import { answerId, date, room, roomId } from "./native-fixtures";
import type { MatrixFigure } from "../src/lib/figures";
import type { Message } from "../src/lib/types";
import type { Visualization } from "../src/lib/visualizations";

// The policy matrix the API materializer produces from pages 7 and 8, which an API test keeps current.
const matrix: MatrixFigure = JSON.parse(readFileSync(join(__dirname, "figure-matrix.json"), "utf8"));
const document = "School attendance responsibilities - August 2024.pdf";
const citations = [1, 2].map((n) => ({ n, document_id: "guidance", filename: document, page_start: 6 + n, page_end: 6 + n, snippet: "Duties by actor", document_status: "indexed" as const }));

async function savedMatrix(page: import("@playwright/test").Page, content: MatrixFigure = matrix) {
  const activity: ActivityMessage = { id: "mx-activity", role: "activity", activityType: "knowledge-figure", content };
  const answer: Message = { id: answerId, chatroom_id: roomId, role: "assistant", content: "", created_at: date, status: "completed", visualization_id: answerId,
    visualization_root_id: answerId, user_message_id: "question", citations, parts: [{ type: "activity", id: activity.id }], usage: { cost_usd: 0.01, input_tokens: 1, output_tokens: 1 }, reasoning_effort: "low" };
  const visual: Visualization = { id: answerId, title: content.title, activities: [activity], view: { state: {} }, revision: 1, updated_at: date, read_only: false, citations };
  await mockApi(page);
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
}

for (const width of [390, 1440]) {
  for (const colorScheme of ["light", "dark"] as const) {
    test(`a policy matrix shows each verified sentence with its heading at ${width} px in ${colorScheme}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      await savedMatrix(page);
      await page.goto(`/chat/${roomId}`);
      const shown = page.locator('[data-figure="mx-activity"]');
      await expect(shown.locator("figcaption").getByText(matrix.title)).toBeVisible();
      await expect(shown.locator("figcaption")).toContainText(`[1] [2] ${document}`);
      await expect(shown.getByText("Agree a joint approach for all severely absent pupils with the local authority.").filter({ visible: true })).toBeVisible();
      await expect(shown.getByText("Severely absent pupils · Schools are expected to · [2], p. 8").filter({ visible: true }).first()).toBeVisible();
      const overflow = await shown.evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(overflow).toBeLessThanOrEqual(1);
      await expect(page.getByRole("group", { name: "Sources" }).getByRole("button")).toHaveCount(2);
    });
  }
}

test("a cell without a verified clause says so", async ({ page }) => {
  const cells = matrix.cells.map((row, at) => row.map((cell, column) => at === 1 && column === 1 ? { clause: null, heading: null, section: null, source: null, page: null } : cell));
  await savedMatrix(page, { ...matrix, cells, caveats: ["1 of 4 cells: not verified from the selected passages."] });
  await page.goto(`/chat/${roomId}`);
  const shown = page.locator('[data-figure="mx-activity"]');
  await expect(shown.getByRole("table").getByText("Not verified from the selected passages")).toBeVisible();
  await expect(shown).toContainText("1 of 4 cells: not verified from the selected passages.");
});
