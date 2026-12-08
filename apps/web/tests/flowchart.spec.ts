import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

// A reporting decision as the server sends it from draw_flowchart: a title, then the graph that ELK lays out.
const nodes = [
  { id: "start", kind: "start", label: "Accident involving a member of the public" },
  { id: "work", kind: "decision", label: "Was it work-related?" },
  { id: "hurt", kind: "decision", label: "Was the person taken from the scene to hospital for treatment?" },
  { id: "hospital", kind: "decision", label: "Did the accident happen at a hospital?" },
  { id: "specified", kind: "decision", label: "Was the injury a specified injury?" },
  { id: "report", kind: "outcome", label: "Report it at www.hse.gov.uk/riddor/report-an-incident" },
  { id: "none", kind: "outcome", label: "Not reportable under this rule" },
];
const edges = [
  { origin: "start", target: "work" }, { origin: "work", target: "hurt", label: "Yes" }, { origin: "work", target: "none", label: "No" },
  { origin: "hurt", target: "hospital", label: "Yes" }, { origin: "hurt", target: "none", label: "No" },
  { origin: "hospital", target: "specified", label: "Yes" }, { origin: "hospital", target: "report", label: "No" },
  { origin: "specified", target: "report", label: "Yes" }, { origin: "specified", target: "none", label: "No" },
];
const components = [
  { id: "root", component: "Column", children: ["title", "flow"] },
  { id: "title", component: "Title", text: "Public accident: RIDDOR test", size: "md" },
  { id: "flow", component: "Flowchart", label: "Public accident: RIDDOR test", nodes, edges },
];

for (const [width, scheme] of [[1440, "light"], [390, "dark"]] as const) {
  test(`a flowchart's branches keep their own lines and its boxes fit the column at ${width}px ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1200 });
    await page.emulateMedia({ colorScheme: scheme });
    await mockApi(page);
    const visual = visualization();
    (visual.activities[0].content.operations as { createSurface: { components: unknown[] } }[])[0].createSurface.components = components;
    await mockRooms(page, [room]);
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer()], has_more: false } }));
    await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
    await page.goto(`/chat/${roomId}`);
    const figure = page.locator("[data-activity-id]");
    const drawing = figure.locator("svg[data-flowchart]");
    await expect(drawing).toBeVisible();
    const shown = await drawing.locator("text").allTextContents();
    // Each box's words and each branch label are drawn, a long web address broken inside its box.
    for (const node of nodes) expect(shown.join(" ").replace(/\s+/g, " ")).toContain(node.label.split(" ")[0]);
    expect(shown.filter((text) => text === "Yes")).toHaveLength(4);
    const [inner, outer] = [await drawing.boundingBox(), await page.locator(`#message-${answerId}`).boundingBox()];
    expect(inner!.x + inner!.width).toBeLessThanOrEqual(outer!.x + outer!.width + 1);
    // No two connectors run along the same line, so every branch reads to its own box.
    const fused = await drawing.evaluate((svg) => {
      const segments = [...svg.querySelectorAll("path[marker-end]")].flatMap((path, edge) => {
        const points = (path.getAttribute("d") ?? "").replace(/[ML]/g, " ").trim().split(/\s+/).map(Number);
        return points.slice(2).filter((_, i) => i % 2 === 0).map((_, i) => ({ edge, x1: points[2 * i], y1: points[2 * i + 1], x2: points[2 * i + 2], y2: points[2 * i + 3] }));
      });
      const span = (a: number, b: number, c: number, d: number) => Math.min(Math.max(a, b), Math.max(c, d)) - Math.max(Math.min(a, b), Math.min(c, d));
      return segments.filter((a, i) => segments.some((b, j) => j > i && a.edge !== b.edge && (
        (a.y1 === a.y2 && b.y1 === b.y2 && a.y1 === b.y1 && span(a.x1, a.x2, b.x1, b.x2) > 3) ||
        (a.x1 === a.x2 && b.x1 === b.x2 && a.x1 === b.x1 && span(a.y1, a.y2, b.y1, b.y2) > 3)))).length;
    });
    expect(fused).toBe(0);
    // Screen readers read the flow as its branches, from each question to the box it leads to.
    await expect(figure.locator("figcaption li")).toHaveCount(edges.length);
    await expect(figure.locator("figcaption")).toContainText("Was it work-related?, No: Not reportable under this rule");
  });
}
