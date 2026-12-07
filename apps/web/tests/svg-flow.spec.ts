import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

// A reporting decision flow, drawn as the visual agent would write it with Svg primitives.
const box = (y: number, _text: string, accent = false) => ({ x: 60, y, width: 220, height: 44, rx: 8, fill: "none", stroke: accent ? "info" : "tertiary" });
const label = (y: number, text: string, accent = false) => ({ x: 170, y: y + 27, text, size: 13, anchor: "middle", fill: accent ? "info" : "default" });
const steps: [number, string, boolean][] = [[10, "Accident at work", false], [90, "Death or specified injury?", false], [170, "Over 7 days off work?", false], [250, "Report online", true]];
const svg = {
  id: "root", component: "Svg", viewBox: "0 0 340 304", width: "min(100%, 340px)", label: "When to report an accident under RIDDOR",
  rects: [...steps.map(([y, t, a]) => box(y, t, a)), { x: 290, y: 98, width: 48, height: 28, rx: 6, fill: "none", stroke: "info" }],
  texts: [...steps.map(([y, t, a]) => label(y, t, a)), { x: 314, y: 117, text: "Report", size: 11, anchor: "middle", fill: "info" },
    { x: 176, y: 162, text: "No", size: 11, anchor: "start", fill: "secondary" }, { x: 176, y: 242, text: "Yes", size: 11, anchor: "start", fill: "secondary" }, { x: 285, y: 108, text: "Yes", size: 11, anchor: "end", fill: "secondary" }],
  lines: [{ x1: 170, y1: 54, x2: 170, y2: 90, stroke: "tertiary" }, { x1: 170, y1: 134, x2: 170, y2: 170, stroke: "tertiary" }, { x1: 170, y1: 214, x2: 170, y2: 250, stroke: "tertiary" }, { x1: 280, y1: 112, x2: 290, y2: 112, stroke: "tertiary" }],
};

for (const [width, scheme] of [[1440, "light"], [1440, "dark"], [390, "light"], [390, "dark"]] as const) {
  test(`a flowchart drawn with Svg fits the column and reads at ${width}px ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ colorScheme: scheme });
    await mockApi(page);
    const visual = visualization();
    (visual.activities[0].content.operations as { createSurface: { components: unknown[] } }[])[0].createSurface.components = [svg];
    await mockRooms(page, [room]);
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer()], has_more: false } }));
    await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
    await page.goto(`/chat/${roomId}`);
    const figure = page.locator("[data-activity-id]");
    await expect(figure.getByText("Death or specified injury?")).toBeVisible();
    const drawing = figure.locator("svg").first();
    const [inner, outer] = [await drawing.boundingBox(), await page.locator(`#message-${answerId}`).boundingBox()];
    // The drawing shrinks with a narrow column and stops at 340 px on a wide one.
    expect(inner!.width).toBeLessThanOrEqual(Math.min(340, outer!.width) + 1);
    expect(inner!.x + inner!.width).toBeLessThanOrEqual(outer!.x + outer!.width + 1);
    const label = await figure.getByText("Report online").evaluate((node) => getComputedStyle(node).fill);
    const box = await figure.locator("svg rect").first().evaluate((node) => getComputedStyle(node).fill);
    expect(label).not.toBe(box);
    await figure.screenshot({ path: `../../.work/svg-flow-${width}-${scheme}.png` });
  });
}
