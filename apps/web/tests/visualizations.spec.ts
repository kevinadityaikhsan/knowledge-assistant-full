import { expect, test, type Locator, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { PDFDocument } from "pdf-lib";
import sharp from "sharp";
import { mockApi, mockRooms } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

/** The saved visual's chart, found by the title it draws. */
const chart = (scope: Page | Locator) => scope.getByText("Revenue by year", { exact: true });

async function savedView(page: Page) {
  await mockApi(page);
  const visual = visualization();
  await mockRooms(page, [room]);
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [answer()], has_more: false } }));
  await page.route(`**/api/v1/chatrooms/${roomId}/visualizations?**`, (route) => route.fulfill({ json: {
    items: [{ id: answerId, root_id: answerId, title: visual.title, created_at: visual.updated_at, versions: 1 }], has_more: false,
  } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization/versions`, (route) => route.fulfill({ json: {
    items: [{ id: answerId, title: visual.title, parent_id: null, created_at: visual.updated_at }], has_more: false, chatroom_id: roomId,
  } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({ json: visual }));
  return { visual };
}

test("the Download menu saves a readable PNG image", async ({ page }, info) => {
  await savedView(page);
  await page.goto(`/chat/${roomId}`);
  await expect(chart(page)).toBeVisible();
  await page.getByRole("button", { name: "Download", exact: true }).hover();
  await expect(page.getByRole("menuitem")).toHaveText(["PNG", "PDF", "Word"]);
  await page.getByRole("menuitem", { name: "PNG", exact: true }).hover();
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("menuitem", { name: "PNG", exact: true }).click(),
  ]);
  expect(file.suggestedFilename()).toBe("Revenue.png");
  const path = info.outputPath(file.suggestedFilename());
  await file.saveAs(path);
  const image = await sharp(await readFile(path)).metadata();
  expect(image.format).toBe("png");
  expect(image.width).toBeGreaterThan(100);
  expect(image.height).toBeGreaterThan(100);
  const pixels = await sharp(await readFile(path)).stats();
  expect(pixels.channels.some((channel) => channel.stdev > 5)).toBe(true);
});

test("a table wider than a phone exports whole, at the width it scrolls to", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const { visual } = await savedView(page);
  const create = (visual.activities[0].content.operations as { createSurface: { components: Record<string, unknown>[] } }[])[0].createSurface;
  const columns = ["Local authority", ...["Primary", "Secondary", "Special", "All schools"].flatMap((kind) => [`${kind} (pupils)`, `${kind} (%)`])];
  create.components = [{ id: "root", component: "Table", columns, rows: [["Darlington", "1,113", "9.0", "1,187", "13.6", "100", "24.9", "2,400", "11.1"]] }];
  await page.goto(`/chat/${roomId}`);
  const scroller = page.locator("[data-activity-id] .a2ui-std-table-wrap");
  await expect(scroller).toBeVisible();
  const [scrolls, shows] = await scroller.evaluate((node) => [node.scrollWidth, node.clientWidth]);
  expect(scrolls).toBeGreaterThan(shows);
  await page.getByRole("button", { name: "Download", exact: true }).click();
  const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: "PNG", exact: true }).click()]);
  const path = info.outputPath(file.suggestedFilename());
  await file.saveAs(path);
  const image = await sharp(await readFile(path)).metadata();
  // The image is drawn at twice its width, and holds the columns a 390 px phone scrolls to.
  expect(image.width!).toBeGreaterThan(2 * 390);
});

test("the Download menu closes after hover leaves and remains keyboard accessible", async ({ page }) => {
  await savedView(page);
  await page.goto(`/chat/${roomId}`);
  await expect(chart(page)).toBeVisible();
  const trigger = page.getByRole("button", { name: "Download", exact: true });
  await trigger.hover();
  await expect(page.getByRole("menu")).toBeVisible();
  const bounds = await page.getByRole("menu").boundingBox();
  expect(bounds!.width).toBeLessThan(85);
  expect(bounds!.height).toBeLessThan(120);
  const composer = await page.getByRole("textbox", { name: "Your question" }).boundingBox();
  await page.mouse.move(composer!.x + 20, composer!.y + 20, { steps: 6 });
  await expect(page.getByRole("menu")).toBeHidden();
  await trigger.focus();
  await trigger.press("ArrowDown");
  await expect(page.getByRole("menuitem").first()).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("menu")).toBeHidden();
});

test("the Download menu offers three formats and saves a Word document", async ({ page }, info) => {
  await savedView(page);
  await page.goto(`/chat/${roomId}`);
  await expect(chart(page)).toBeVisible();
  await page.getByRole("button", { name: "Download", exact: true }).click();
  await expect(page.getByRole("menuitem")).toHaveText(["PNG", "PDF", "Word"]);
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("menuitem", { name: "Word", exact: true }).click(),
  ]);
  expect(file.suggestedFilename()).toBe("Revenue.docx");
  const path = info.outputPath("Revenue.docx");
  await file.saveAs(path);
  const archive = await readFile(path);
  expect(archive.subarray(0, 2).toString()).toBe("PK");
  expect(archive.includes(Buffer.from("word/document.xml"))).toBe(true);
  expect(archive.includes(Buffer.from("word/media/"))).toBe(true);
});

test("the host downloads a PDF from the current panel without an answer run", async ({ page }, info) => {
  await savedView(page);
  await page.goto(`/chat/${roomId}`);
  await expect(chart(page)).toBeVisible();
  const requests: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && /copilotkit|\/messages/.test(request.url())) requests.push(request.url());
  });
  await page.getByRole("button", { name: "Download", exact: true }).click();
  const [file] = await Promise.all([
    page.waitForEvent("download", { timeout: 20_000 }),
    page.getByRole("menuitem", { name: "PDF", exact: true }).click(),
  ]);
  expect(file.suggestedFilename()).toBe("Revenue.pdf");
  const path = info.outputPath("Revenue.pdf");
  await file.saveAs(path);
  const pdf = await PDFDocument.load(await readFile(path));
  expect(pdf.getTitle()).toBe("Revenue");
  expect(pdf.getPageCount()).toBe(1);
  expect(pdf.getPage(0).getHeight()).toBeGreaterThan(100);
  expect(requests).toEqual([]);
});

test("a long panel downloads intact on one continuous PDF page", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 840 });
  await savedView(page);
  await page.goto(`/chat/${roomId}`);
  await expect(chart(page)).toBeVisible();
  await page.locator("[data-activity-id] > div").first().evaluate((node) => { node.style.paddingBottom = "900px"; });
  await page.getByRole("button", { name: "Download", exact: true }).click();
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("menuitem", { name: "PDF", exact: true }).click(),
  ]);
  const path = info.outputPath("Revenue.pdf");
  await file.saveAs(path);
  const pdf = await PDFDocument.load(await readFile(path));
  expect(pdf.getPageCount()).toBe(1);
  expect(pdf.getPage(0).getHeight()).toBeGreaterThan(pdf.getPage(0).getWidth() * 2);
});

test("visual index opens saved views without loading older transcript pages", async ({ page }) => {
  const saved = await savedView(page);
  const recentId = "333333333333333333333333";
  const recent = { ...answer(), id: recentId, content: "A recent plain answer.", parts: [], visualization_id: null };
  let earlierPages = 0;
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => {
    const before = new URL(route.request().url()).searchParams.get("before");
    if (before) { expect(before).toBe(recentId); earlierPages++; }
    return route.fulfill({ json: { items: before ? [answer()] : [recent], has_more: !before } });
  });
  await page.route(`**/api/v1/chatrooms/${roomId}/visualizations?**`, (route) => route.fulfill({ json: {
    items: [{ id: answerId, root_id: answerId, title: "Saved revenue view", created_at: saved.visual.updated_at, versions: 1 }], has_more: false,
  } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization/versions`, (route) => route.fulfill({ json: {
    items: [{ id: answerId, title: "Saved revenue view", parent_id: null, created_at: saved.visual.updated_at }], has_more: false, chatroom_id: roomId,
  } }));
  await page.goto(`/chat/${roomId}`);
  await expect(chart(page)).toHaveCount(0);
  await page.getByRole("button", { name: "Visuals", exact: true }).focus();
  await page.keyboard.press("Enter");
  const entry = page.getByRole("link", { name: /Saved revenue view/ });
  await entry.focus();
  await page.keyboard.press("Enter");
  await expect(chart(page)).toBeVisible();
  await expect(page.getByRole("dialog", { name: "Saved revenue view" })).toBeVisible();
  expect(earlierPages).toBe(0);
});

for (const width of [390, 1440]) {
  test(`earlier versions open in the viewer while chat keeps the current view at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 });
    const saved = await savedView(page);
    const currentId = "333333333333333333333333";
    const independentId = "444444444444444444444444";
    const current = structuredClone(saved.visual);
    current.id = currentId;
    current.title = "Updated revenue comparison";
    current.activities[0].id = "call-current-activity";
    const latest = { ...answer(), id: currentId, content: "Updated comparison.", visualization_id: currentId, visualization_parent_id: answerId, visualization_root_id: answerId,
      parts: [{ type: "activity", id: current.activities[0].id }] };
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, (route) => route.fulfill({ json: { items: [latest, answer()], has_more: false } }));
    await page.route(`**/api/v1/messages/${currentId}/visualization`, (route) => route.fulfill({ json: current }));
    // The listing shows one entry per family, whose versions come from their own endpoint.
    await page.route(`**/api/v1/chatrooms/${roomId}/visualizations?**`, (route) => route.fulfill({ json: { items: [
      { id: independentId, root_id: independentId, title: "Separate operating costs view", created_at: current.updated_at, versions: 1 },
      { id: currentId, root_id: answerId, title: current.title, created_at: current.updated_at, versions: 2 },
    ], has_more: false } }));
    await page.route(`**/api/v1/messages/${currentId}/visualization/versions`, (route) => route.fulfill({ json: { items: [
      { id: currentId, title: current.title, parent_id: answerId, created_at: current.updated_at },
      { id: answerId, title: "Earlier revenue view", parent_id: null, created_at: saved.visual.updated_at },
    ], has_more: false, chatroom_id: roomId } }));
    await page.goto(`/chat/${roomId}`);
    await expect(page.getByRole("button", { name: "Earlier visualization", exact: true })).toBeVisible();
    await expect(chart(page)).toHaveCount(1);
    await expect(page.getByText("Earlier revenue view", { exact: true })).toHaveCount(0);
    await page.getByRole("button", { name: "Visuals", exact: true }).click();
    await expect(page.getByText("Earlier revenue view", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("link", { name: /Separate operating costs view/ })).toBeVisible();
    await page.getByRole("link", { name: /Updated revenue comparison/ }).click();
    const viewer = page.getByRole("dialog", { name: "Earlier revenue view" });
    await expect(viewer.getByRole("combobox", { name: "Visualization version" })).toHaveValue(currentId);
    await expect(viewer.getByRole("option")).toHaveCount(2);
    await viewer.getByRole("combobox", { name: "Visualization version" }).selectOption(answerId);
    await expect(chart(viewer)).toBeVisible();
    await expect(viewer.getByRole("button", { name: "Adjust" })).toHaveCount(0);
    await viewer.getByRole("button", { name: "Close expanded view" }).click();
    await expect(chart(page)).toHaveCount(1);
    const chats = page.getByRole("navigation", { name: "Chats", exact: true });
    if (width > 1024) {
      await page.getByRole("button", { name: "Narrow the sidebar", exact: true }).click();
      await expect(chats).toBeHidden();
      await page.getByRole("button", { name: "Widen the sidebar", exact: true }).click();
      await expect(chats).toBeVisible();
    } else {
      await page.getByRole("button", { name: "Open the menu", exact: true }).click();
      await expect(chats).toBeVisible();
      await page.getByRole("button", { name: "Close", exact: true }).click();
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `../../.work/chat-revisions-${width}.png`, fullPage: true });
  });

  test(`visualization request remains selected when admission fails at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 });
    await savedView(page);
    await page.route("**/api/copilotkit", (route) => route.request().postDataJSON()?.method === "info"
      ? route.fallback() : route.fulfill({ status: 503, json: { error: { code: "UNAVAILABLE", message: "Please retry.", details: null } } }));
    await page.goto(`/chat/${roomId}`);
    const toggle = page.getByRole("button", { name: "Visualize", exact: true });
    await toggle.focus();
    await toggle.press("Space");
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("textbox", { name: "Your question" }).fill("Compare the reported periods");
    await page.getByRole("button", { name: "Send question" }).click();
    await expect(page.getByRole("textbox", { name: "Your question" })).toHaveValue("Compare the reported periods");
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("button", { name: "Send question" })).toBeEnabled();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `../../.work/visualization-option-${width}.png`, fullPage: true });
  });
}

for (const width of [390, 1440]) {
  test(`a saved visual draws in the host's chart colours in both themes with one composer at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 });
    await savedView(page);
    await page.goto(`/chat/${roomId}`);
    await expect(chart(page)).toBeVisible();
    await expect(page.getByText("Revenue increased between the reported periods.", { exact: false })).toHaveCount(1);
    await expect(page.getByRole("textbox", { name: "Your question" })).toHaveCount(1);
    const bar = page.locator("[data-activity-id] .recharts-bar-rectangle path").first();
    const fill = () => bar.evaluate((node) => getComputedStyle(node).fill);
    const host = () => page.evaluate(() => {
      const probe = document.createElement("div");
      probe.style.color = "var(--chart-1)";
      document.body.append(probe);
      const color = getComputedStyle(probe).color;
      probe.remove();
      return color;
    });
    expect(await fill()).toBe(await host());
    const light = await fill();
    await page.emulateMedia({ colorScheme: "dark" });
    await expect(page.locator("html")).toHaveClass(/dark/);
    await expect.poll(fill).not.toBe(light);
    expect(await fill()).toBe(await host());
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `../../.work/surface-${width}.png`, fullPage: true });
  });
}

test("Adjust focuses the main composer and names the visual the next question changes", async ({ page }) => {
  await savedView(page);
  const runs: unknown[] = [];
  await page.route("**/api/copilotkit", (route) => {
    const envelope = route.request().postDataJSON();
    if (envelope.method === "info") return route.fallback();
    runs.push(envelope.body);
    return route.fulfill({ contentType: "text/event-stream", body: [
      { type: "RUN_STARTED", threadId: roomId, runId: envelope.body.runId },
      { type: "RUN_FINISHED", threadId: roomId, runId: envelope.body.runId },
    ].map((item) => `data: ${JSON.stringify(item)}\n\n`).join("") });
  });
  await page.goto(`/chat/${roomId}`);
  await expect(chart(page)).toBeVisible();
  await page.getByRole("button", { name: "Adjust", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Your question" })).toBeFocused();
  await page.getByRole("textbox", { name: "Your question" }).fill("Explain the selected period");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect.poll(() => runs.length).toBe(1);
  expect(runs[0]).toMatchObject({ threadId: roomId, forwardedProps: { visualization_id: answerId } });
});

test("retired evidence does not execute a saved activity", async ({ page }) => {
  const state = await savedView(page);
  state.visual.activities = [];
  state.visual.read_only = true;
  state.visual.citations[0].document_status = "inactive";
  await page.goto(`/chat/${roomId}`);
  await expect(page.getByText("This saved view is available as a source summary.", { exact: false })).toBeVisible();
  await expect(chart(page)).toHaveCount(0);
});

test("adjusting from the full-screen viewer focuses the question once the viewer closes", async ({ page }) => {
  const saved = await savedView(page);
  await page.route(`**/api/v1/chatrooms/${roomId}/visualizations?**`, (route) => route.fulfill({ json: {
    items: [{ id: answerId, root_id: answerId, title: "Revenue", created_at: saved.visual.updated_at, versions: 1 }], has_more: false,
  } }));
  await page.goto(`/chat/${roomId}`);
  await expect(chart(page)).toBeVisible();
  await page.getByRole("button", { name: "Expand visual" }).click();
  const viewer = page.getByRole("dialog", { name: "Revenue" });
  await expect(chart(viewer)).toBeVisible();
  await viewer.getByRole("button", { name: "Adjust", exact: true }).click();
  await expect(viewer).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Your question" })).toBeFocused();
  await expect(page).toHaveURL(new RegExp(`/chat/${roomId}$`));
});

for (const [name, page_] of [
  ["no version", { items: [], has_more: false, chatroom_id: roomId }],
  ["another chat's view", { items: [{ id: answerId, title: "Revenue", parent_id: null, created_at: room.created_at }], has_more: false, chatroom_id: "555555555555555555555555" }],
] as const) {
  test(`a view link with ${name} says the view is unavailable here`, async ({ page }) => {
    await savedView(page);
    await page.route(`**/api/v1/messages/${answerId}/visualization/versions`, (route) => route.fulfill({ json: page_ }));
    await page.goto(`/chat/${roomId}?view=${answerId}`);
    await expect(page.getByRole("dialog").getByRole("status")).toHaveText("This visualization is unavailable in this chat.");
    await expect(chart(page.getByRole("dialog"))).toHaveCount(0);
  });
}

test("a version older than the listed ones opens in the viewer", async ({ page }) => {
  const { visual } = await savedView(page);
  // A version the chat never loaded, beyond the newest versions the family lists.
  const older = "888888888888888888888888";
  await page.route(`**/api/v1/messages/${older}/visualization/versions`, (route) => route.fulfill({ json: {
    items: [{ id: answerId, title: "Revenue", parent_id: null, created_at: room.created_at }],
    has_more: true, chatroom_id: roomId,
  } }));
  await page.route(`**/api/v1/messages/${older}/visualization`, (route) => route.fulfill({ json: { ...visual, id: older } }));
  await page.goto(`/chat/${roomId}?view=${older}`);
  const viewer = page.getByRole("dialog");
  await expect(chart(viewer)).toBeVisible();
  // With one listed version, the opened older one still offers the switch to it.
  const version = viewer.getByLabel("Visualization version");
  await expect(version).toHaveValue(older);
  await version.selectOption(answerId);
  await expect(version).toHaveValue(answerId);
});

test("an older version stays selectable after switching to a listed one", async ({ page }) => {
  const { visual } = await savedView(page);
  const older = "888888888888888888888888";
  const newer = "777777777777777777777777";
  await page.route(`**/api/v1/messages/${older}/visualization/versions`, (route) => route.fulfill({ json: {
    items: [
      { id: newer, title: "Revenue", parent_id: answerId, created_at: room.created_at },
      { id: answerId, title: "Revenue", parent_id: null, created_at: room.created_at },
    ],
    has_more: true, chatroom_id: roomId,
  } }));
  for (const id of [older, newer]) {
    await page.route(`**/api/v1/messages/${id}/visualization`, (route) => route.fulfill({ json: { ...visual, id } }));
  }
  await page.goto(`/chat/${roomId}?view=${older}`);
  const version = page.getByRole("dialog").getByLabel("Visualization version");
  await version.selectOption(answerId);
  await expect(version).toHaveValue(answerId);
  await version.selectOption({ label: "An earlier version" });
  await expect(version).toHaveValue(older);
});

test("a view that failed to load in another chat shows no error or retry here", async ({ page }) => {
  await savedView(page);
  const other = { ...room, id: "666666666666666666666666", title: "Other chat" };
  await mockRooms(page, [room, other]);
  await page.route(`**/api/v1/chatrooms/${other.id}/messages?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.route(`**/api/v1/chatrooms/${other.id}/visualizations?**`, (route) => route.fulfill({ json: { items: [], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, (route) => route.fulfill({
    status: 500, json: { error: { code: "INTERNAL", message: "The view could not be loaded.", details: null } },
  }));
  await page.goto(`/chat/${roomId}?view=${answerId}`);
  await expect(page.getByRole("dialog").getByRole("button", { name: "Try again" })).toBeVisible();
  // The query cache survives client-side navigation, which a reload would clear.
  await page.getByRole("button", { name: "Close expanded view" }).click();
  await page.getByRole("link", { name: "Other chat" }).click();
  await expect(page).toHaveURL(new RegExp(`/chat/${other.id}$`));
  await page.evaluate((path) => window.history.pushState(null, "", path), `/chat/${other.id}?view=${answerId}`);
  const viewer = page.getByRole("dialog");
  await expect(viewer.getByRole("status")).toHaveText("This visualization is unavailable in this chat.");
  await expect(viewer.getByRole("button", { name: "Try again" })).toHaveCount(0);
});


test("a headline figure bound to one row's value shows that value", async ({ page }) => {
  const { visual } = await savedView(page);
  const create = (visual.activities[0].content.operations as { createSurface: { components: Record<string, unknown>[] } }[])[0].createSurface;
  create.components = [
    { id: "root", component: "Card", children: ["label", "value"] },
    { id: "label", component: "Caption", text: "Revenue, 2024 (USD)" },
    { id: "value", component: "Title", text: { "@path": "/q1_table/1/revenue" } },
  ];
  await page.goto(`/chat/${roomId}`);
  const figure = page.locator("[data-activity-id]");
  await expect(figure.getByText("Revenue, 2024 (USD)", { exact: true })).toBeVisible();
  await expect(figure.getByText("1,400", { exact: true })).toBeVisible();
});
