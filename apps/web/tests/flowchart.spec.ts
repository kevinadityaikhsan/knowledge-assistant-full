import { expect, test } from "@playwright/test";
import { mockApi, mockRooms } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

// A reporting decision as the server sends it from draw_flowchart: a title, then the graph that Mermaid draws.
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
    const drawing = figure.locator("[data-flowchart] svg");
    await expect(drawing).toBeVisible();
    // Each box's words and each branch label are drawn, the long web address broken inside its box.
    const shown = (await drawing.textContent())!.replace(/\s+/g, " ");
    for (const node of nodes) expect(shown).toContain(node.label.split(" ")[0]);
    await expect(drawing.locator("g.edgeLabel", { hasText: /^Yes$/ })).toHaveCount(4);
    await expect(drawing.locator("path.flowchart-link")).toHaveCount(edges.length);
    const [inner, outer] = [await drawing.boundingBox(), await page.locator(`#message-${answerId}`).boundingBox()];
    expect(inner!.x + inner!.width).toBeLessThanOrEqual(outer!.x + outer!.width + 1);
    // Outcomes are told apart from questions and steps by their own border colour.
    const [outcome, primary] = await drawing.evaluate((svg) => {
      const probe = svg.ownerDocument.body.appendChild(Object.assign(svg.ownerDocument.createElement("i"), { style: "color: var(--primary)" }));
      const colours = [getComputedStyle(svg.querySelector(".node.outcome rect")!).stroke, getComputedStyle(probe).color];
      probe.remove();
      return colours;
    });
    expect(outcome).toBe(primary);
    // No two connectors run along the same line, so every branch reads to its own box.
    const fused = await drawing.evaluate((svg) => {
      const lines = [...svg.querySelectorAll<SVGPathElement>("path.flowchart-link")].map((path) => {
        const points: DOMPoint[] = [];
        for (let at = 0; at <= path.getTotalLength(); at += 2) points.push(path.getPointAtLength(at));
        return points.slice(5, -5);
      });
      let shared = 0;
      lines.forEach((line, i) => lines.slice(i + 1).forEach((other) => {
        shared += line.filter((p) => other.some((q) => Math.abs(p.x - q.x) <= 1.5 && Math.abs(p.y - q.y) <= 1.5)).length;
      }));
      return shared;
    });
    expect(fused).toBe(0);
    // Screen readers read the flow as its branches, from each question to the box it leads to.
    await expect(figure.locator("figcaption li")).toHaveCount(edges.length);
    await expect(figure.locator("figcaption")).toContainText("Was it work-related?, No: Not reportable under this rule");
  });
}
