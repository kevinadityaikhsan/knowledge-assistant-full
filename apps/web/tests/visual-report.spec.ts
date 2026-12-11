import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

// Renders each visual of a check_visual_answers.py report in the chat page, run with REPORT set to the report's path.
const report = process.env.REPORT;
const raw = report ? readFileSync(report, "utf8") : "{}";
const results: { id: string; visualization?: { activities: object[] } | null }[] = JSON.parse(raw.slice(raw.indexOf("{"))).results ?? [];
const shots = `${report?.replace(/\.json$/, "")}-shots`;

// What a reader would miss: text cut by its drawing, content scrolled out of sight and column names shown as labels.
function measure(root: Element) {
  const clipped = [...root.querySelectorAll("svg text")].filter((node) => {
    const box = node.getBoundingClientRect();
    const frame = (node as SVGElement).ownerSVGElement?.getBoundingClientRect();
    return frame && box.width > 0 && (box.left < frame.left - 1 || box.right > frame.right + 1 || box.top < frame.top - 1 || box.bottom > frame.bottom + 1);
  }).map((node) => node.textContent);
  const overflowing = [...root.querySelectorAll<HTMLElement>("*")]
    .filter((node) => node.scrollWidth > node.clientWidth + 1 && ["auto", "scroll"].includes(getComputedStyle(node).overflowX))
    .map((node) => `${node.tagName.toLowerCase()} ${node.scrollWidth}>${node.clientWidth}`);
  const columnNames = (root as HTMLElement).innerText.match(/\b[a-z0-9]+(?:_[a-z0-9]+)+\b/g) ?? [];
  return { clipped, overflowing, columnNames };
}

for (const result of results.filter((item) => item.visualization)) {
  for (const [width, scheme] of [[1440, "light"], [390, "dark"]] as const) {
    test(`${result.id} at ${width} px in ${scheme} mode`, async ({ page }) => {
      await page.setViewportSize({ width, height: 1400 });
      await page.emulateMedia({ colorScheme: scheme });
      await mockApi(page);
      const activity = result.visualization!.activities[0];
      const message = { ...answer(), parts: [{ type: "activity", id: (activity as { id: string }).id }] };
      await mockRooms(page, [room]);
      await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [message], has_more: false } }));
      await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: { ...visualization(), title: result.id, activities: [activity] } }));
      await page.goto(`/chat/${roomId}`);
      const surface = page.locator("[data-activity-id]");
      await expect(surface).toBeAttached();
      // A chart shows a placeholder until its library loads, so the capture waits for the marks.
      await expect(surface.locator("[data-chart-pending]")).toHaveCount(0, { timeout: 15_000 });
      mkdirSync(shots, { recursive: true });
      const file = `${shots}/${result.id}-${width}`;
      await surface.screenshot({ path: `${file}.png` });
      writeFileSync(`${file}.json`, JSON.stringify(await surface.evaluate(measure)));
    });
  }
}
