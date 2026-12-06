import { expect, test } from "@playwright/test";

import { mockApi, mockPdf } from "./fixtures";
import { answer, answerId, room, roomId, visualization } from "./native-fixtures";

for (const width of [390, 1440]) {
  test.describe(`${width}px citations`, () => {
    test.use({ viewport: { width, height: 1000 }, hasTouch: width === 390, isMobile: width === 390 });
    test("cited sources stay compact and open directly", async ({ page }, testInfo) => {
      await mockApi(page);
      const visual = visualization();
      visual.citations = Array.from({ length: 12 }, (_, index) => ({
        ...visual.citations[0], n: index + 1, filename: `Policy ${index + 1}.pdf`, page_start: index + 1, page_end: index + 1,
      }));
      visual.activities[0].content = {
        ...visual.activities[0].content,
        html: ["<html><body><h2>Policy comparison</h2><p>Supported facts [1] [3] [5] [8] [12].</p><button id='exception'>Show exception</button><p id='extra' hidden>Exception [9].</p></body></html>"],
        jsFunctions: "function initialize(){const indexes=[4]; document.getElementById('exception').onclick=()=>{document.getElementById('extra').hidden=false}}",
        jsExpressions: ["initialize()"],
      };
      const message = { ...answer(), content: "Summary [2].", parts: [{ type: "text", id: "summary", text: "Summary [2]." }, { type: "activity", id: visual.activities[0].id }], citations: visual.citations };
      const opened: number[] = [];
      // A wide screen shows the page beside the chat, and a phone offers it in a dialog.
      const opening = (name: string) => width > 768
        ? page.getByRole("complementary", { name: `Source: ${name}`, exact: true }) : page.getByRole("dialog", { name, exact: true });
      await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
      await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [message], has_more: false } }));
      await page.route(`**/api/v1/messages/${answerId}/visualization`, route => route.fulfill({ json: visual }));
      await page.route("**/api/v1/documents/document/file-link?**", route => {
        opened.push(Number(new URL(route.request().url()).searchParams.get("page")));
        return route.fulfill({ json: { url: "/fixture.pdf" } });
      });
      await page.goto(`/chat/${roomId}`);
      const response = page.locator(`#message-${answerId}`);
      await expect(response.frameLocator("iframe").getByRole("button", { name: "Show exception" })).toBeVisible();
      const sources = response.getByRole("group", { name: "Sources", exact: true });
      await expect(sources.getByRole("button")).toHaveCount(4);
      await expect(sources.getByRole("button", { name: "3 more cited sources" })).toBeVisible();
      await expect(sources.getByRole("button", { name: /^Source 4:/ })).toHaveCount(0);
      for (const number of [1, 2, 3]) {
        const card = sources.getByRole("button", { name: new RegExp(`^Source ${number}:`) });
        const filename = await card.getByText(`Policy ${number}.pdf`, { exact: true }).boundingBox();
        const pages = await card.getByText(`p. ${number}`, { exact: true }).boundingBox();
        expect(Math.abs(filename!.y - pages!.y)).toBeLessThan(2);
        expect((await card.boundingBox())!.height).toBeGreaterThanOrEqual(width === 390 ? 44 : 32);
      }
      await sources.screenshot({ path: testInfo.outputPath("source-grid.png") });
      const first = sources.getByRole("button", { name: /^Source 1:/ });
      if (width > 768) {
        await first.hover();
        await expect(page.getByRole("button", { name: "Open the page", exact: true })).toBeVisible();
        await first.click();
      } else await first.tap();
      await expect(opening("Policy 1.pdf")).toBeVisible();
      await expect.poll(() => opened).toContain(1);
      await page.keyboard.press("Escape");
      const second = sources.getByRole("button", { name: /^Source 2:/ });
      await second.focus();
      await second.press(width === 390 ? "Space" : "Enter");
      await expect(opening("Policy 2.pdf")).toBeVisible();
      await page.keyboard.press("Escape");
      await response.frameLocator("iframe").getByRole("button", { name: "Show exception" }).click();
      await expect(sources.getByRole("button", { name: "4 more cited sources" })).toBeVisible();
      const overflow = sources.getByRole("button", { name: "4 more cited sources" });
      await overflow.focus();
      await overflow.press("Enter");
      await expect(page.getByRole("button", { name: "Open source 5, p. 5" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Open source 4, p. 4" })).toHaveCount(0);
      await page.locator('[data-slot="popover-content"]').screenshot({ path: testInfo.outputPath("source-overflow.png") });
      const panel = page.locator('[data-slot="popover-content"]');
      await expect(panel).toBeVisible();
      await page.getByRole("button", { name: "Open source 5, p. 5" }).click();
      await expect(opening("Policy 5.pdf")).toBeVisible();
      if (width > 768) await expect.poll(() => opened).toContain(5);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    });
  });
}

test("hovered source previews do not trap the conversation wheel", async ({ page }) => {
  await mockApi(page);
  const paragraphs = Array.from({ length: 25 }, () => "Document-backed policy details.").join("\n\n");
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
    { ...answer(), id: "latest", content: paragraphs, parts: [], visualization_id: null, citations: [] },
    { ...answer(), content: `${paragraphs}\n\nSupported policy [1].`, parts: [], visualization_id: null },
  ], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  const source = page.locator(`#message-${answerId}`).getByRole("group", { name: "Sources", exact: true }).getByRole("button").first();
  await source.evaluate(element => element.scrollIntoView({ block: "center" }));
  await source.hover();
  await expect(page.locator('[data-slot="popover-content"]')).toBeVisible();
  const view = page.getByRole("region", { name: "Conversation", exact: true });
  for (let step = 0; step < 4; step++) {
    const before = await view.evaluate(element => element.scrollTop);
    await page.mouse.wheel(0, -100);
    await expect.poll(() => view.evaluate(element => element.scrollTop)).toBeLessThan(before - 90);
  }
  await expect(page.locator('[data-slot="popover-content"]')).toHaveCount(0);
});

test("source previews retain full filenames and document status", async ({ page }, testInfo) => {
  await mockApi(page);
  await page.emulateMedia({ colorScheme: "dark" });
  const filename = "Detailed-accounting-and-document-retention-policy-for-all-business-units.pdf";
  const citations = (["deleted", "inactive", "replaced"] as const).map((document_status, index) => ({
    ...visualization().citations[0], n: index + 1, filename: index === 0 ? filename : `${document_status}.pdf`,
    page_start: 10 + index, page_end: 12 + index, document_status,
  }));
  const content = "Supported policy [1] [2] [3].";
  const message = { ...answer(), visualization_id: null, parts: [{ type: "text", id: "text", text: content }], content, citations };
  const opened: number[] = [];
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [message], has_more: false } }));
  await page.route("**/api/v1/documents/document/file-link?**", route => {
    opened.push(Number(new URL(route.request().url()).searchParams.get("page")));
    return route.fulfill({ status: 503, json: { error: { code: "UNAVAILABLE", message: "The file is temporarily unavailable." } } });
  });
  await page.goto(`/chat/${roomId}`);
  const response = page.locator(`#message-${answerId}`);
  const sources = response.getByRole("group", { name: "Sources", exact: true });
  await sources.getByRole("button", { name: /^Source 1:/ }).click();
  const preview = page.locator('[data-slot="popover-content"]');
  await expect(preview.getByText("This document was deleted.", { exact: true })).toBeVisible();
  await expect(preview.getByRole("button", { name: "Open the page" })).toHaveCount(0);
  const fullName = preview.getByText(filename, { exact: true });
  expect(await fullName.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
  expect(opened).toEqual([]);
  await preview.screenshot({ path: testInfo.outputPath("source-status-dark.png") });
  await page.keyboard.press("Escape");
  for (const number of [2, 3]) {
    const source = sources.getByRole("button", { name: new RegExp(`^Source ${number}:`) });
    await source.hover();
    await expect(preview.getByText(number === 2 ? "This document is switched off for answers." : "A newer version replaced this document.", { exact: true })).toBeVisible();
    await source.click();
    await expect(page.getByRole("complementary", { name: `Source: ${number === 2 ? "inactive" : "replaced"}.pdf`, exact: true })).toBeVisible();
    await expect(page.getByRole("complementary", { name: /^Source/ }).getByRole("alert")).toContainText("The file is temporarily unavailable.");
    expect(opened.at(-1)).toBe(9 + number);
    await page.keyboard.press("Escape");
  }
  await response.locator("[data-read-anchor]").first().getByRole("button", { name: /^Source 2:/ }).press("Enter");
  await expect(page.getByRole("complementary", { name: "Source: inactive.pdf", exact: true })).toBeVisible();
});

for (const count of [1, 4]) {
  test(`late ${count} visual citations preserve the following question`, async ({ page }) => {
    await mockApi(page);
    const visual = visualization();
    visual.citations = Array.from({ length: count }, (_, index) => ({ ...visual.citations[0], n: index + 1, filename: `Policy ${index + 1}.pdf` }));
    visual.activities[0].content = { ...visual.activities[0].content, initialHeight: 600, html: ["<head></head><body><main style='height:600px'>Policy overview <span id='citation'></span></main></body>"], jsFunctions: "function initialize(){document.body.dataset.ready='true'}", jsExpressions: ["initialize()"] };
    const question = "How does the exception apply?";
    const content = Array.from({ length: 20 }, () => "A further explanation of the exception.").join("\n\n");
    await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
      { ...answer(), id: "latest", visualization_id: null, parts: [], content, citations: [] },
      { id: "question", role: "user", content: question, status: "completed", created_at: room.created_at },
      { ...answer(), content: "", citations: visual.citations, parts: [{ type: "activity", id: visual.activities[0].id }] },
    ], has_more: false } }));
    await page.route(`**/api/v1/messages/${answerId}/visualization`, route => route.fulfill({ json: visual }));
    await page.goto(`/chat/${roomId}`);
    const followingQuestion = page.getByText(question, { exact: true });
    await followingQuestion.evaluate(element => element.scrollIntoView({ block: "start" }));
    const response = page.locator(`#message-${answerId}`);
    await expect(response.frameLocator("iframe").locator("body")).toHaveAttribute("data-ready", "true");
    await expect.poll(() => response.locator("iframe").evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThanOrEqual(600);
    await followingQuestion.evaluate(element => element.scrollIntoView({ block: "start" }));
    const view = page.getByRole("region", { name: "Conversation", exact: true });
    const bounds = (await view.boundingBox())!;
    await page.mouse.move(bounds.x + 12, bounds.y + bounds.height / 2);
    await page.mouse.wheel(0, -180);
    await view.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    const before = (await followingQuestion.boundingBox())!.y;
    await response.frameLocator("iframe").locator("#citation").evaluate((element, text) => { element.textContent = text; }, visual.citations.map(source => `[${source.n}]`).join(" "));
    await expect(response.getByRole("group", { name: "Sources", exact: true }).getByRole("button")).toHaveCount(count);
    await expect.poll(async () => Math.abs((await followingQuestion.boundingBox())!.y - before)).toBeLessThan(3);
  });
}

test("sandbox measurements survive paused animation frames and SDK notifications", async ({ page }) => {
  await mockApi(page);
  await page.addInitScript(() => {
    const heights: number[] = [];
    Object.assign(window, { observedHeights: heights, legacyResizeMessages: 0 });
    const observer = new MutationObserver(() => {
      const target = document.querySelector('[data-activity-id] .document-ui');
      if (!target) return;
      observer.disconnect();
      new ResizeObserver(() => heights.push(target.getBoundingClientRect().height)).observe(target);
    });
    observer.observe(document, { childList: true, subtree: true });
  });
  const visual = visualization();
  visual.activities[0].content = { ...visual.activities[0].content, initialHeight: 900, html: ["<head></head><body><main style='height:900px'>Measured explanation [1].</main></body>"], jsFunctions: "function initialize(){document.body.dataset.ready='true'}", jsExpressions: ["initialize()"] };
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [answer()], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, route => route.fulfill({ json: visual }));
  await page.goto(`/chat/${roomId}`);
  const frame = page.locator(`#message-${answerId} iframe`);
  await expect.poll(() => frame.evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThanOrEqual(900);
  await expect(page.frameLocator(`#message-${answerId} iframe`).locator("body")).toHaveAttribute("data-ready", "true");
  await page.evaluate(() => window.addEventListener("message", event => {
    if (event.data?.type === "__ck_resize") (window as unknown as { legacyResizeMessages: number }).legacyResizeMessages++;
  }));
  await page.frameLocator(`#message-${answerId} iframe`).locator("body").evaluate(() => { parent.postMessage({ type: "__ck_resize", height: 300 }, "*"); });
  await page.waitForTimeout(100);
  expect(await page.evaluate(() => (window as unknown as { legacyResizeMessages: number }).legacyResizeMessages)).toBe(0);
  const heights = await page.evaluate(() => (window as unknown as { observedHeights: number[] }).observedHeights);
  expect(Math.min(...heights)).toBeGreaterThanOrEqual(900);
  await page.frameLocator(`#message-${answerId} iframe`).locator("body").evaluate(() => { window.requestAnimationFrame = () => 1; });
  await page.frameLocator(`#message-${answerId} iframe`).locator("main").evaluate(element => { element.style.height = "450px"; });
  await expect.poll(() => frame.evaluate(element => element.getBoundingClientRect().height)).toBeLessThan(460);
  await page.frameLocator(`#message-${answerId} iframe`).locator("main").evaluate(element => { element.style.height = "1100px"; });
  await expect.poll(() => frame.evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThanOrEqual(1100);
});

test("loading an earlier visualization preserves the visible reading position", async ({ page }) => {
  await mockApi(page);
  const earlier = visualization();
  earlier.activities[0].content = { ...earlier.activities[0].content, initialHeight: 1600, html: ["<html><body><div style='height:2000px'>Earlier procedure [1].</div></body></html>"], jsFunctions: "", jsExpressions: [] };
  const lastId = "444444444444444444444444";
  const last = visualization();
  last.id = lastId;
  last.activities[0].id = "call-latest-activity";
  last.activities[0].content = { ...last.activities[0].content, initialHeight: 1800, html: ["<html><body><div style='height:1800px'>Latest comparison [1].</div></body></html>"], jsFunctions: "", jsExpressions: [] };
  let release!: () => void;
  let entered!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const requested = new Promise<void>(resolve => { entered = resolve; });
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
    { ...answer(), id: lastId, content: "", parts: [{ type: "activity", id: last.activities[0].id }], visualization_id: lastId, visualization_root_id: lastId },
    { id: "question", role: "user", content: "Compare the asset categories", status: "completed", created_at: room.created_at },
    { ...answer(), content: "", parts: [{ type: "activity", id: earlier.activities[0].id }] },
  ], has_more: false } }));
  await page.route(`**/api/v1/messages/${answerId}/visualization`, async route => { entered(); await gate; await route.fulfill({ json: earlier }); });
  await page.route(`**/api/v1/messages/${lastId}/visualization`, route => route.fulfill({ json: last }));
  await page.goto(`/chat/${roomId}`);
  const view = page.getByRole("region", { name: "Conversation", exact: true });
  await expect.poll(() => page.locator(`#message-${lastId} iframe`).evaluate(frame => frame.getBoundingClientRect().height)).toBeGreaterThan(1700);
  const question = page.getByText("Compare the asset categories", { exact: true });
  await question.scrollIntoViewIfNeeded();
  const box = await view.boundingBox();
  await page.mouse.move(box!.x + 12, box!.y + box!.height / 2);
  await page.mouse.wheel(0, -40);
  await view.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await requested;
  await expect(question).toBeVisible();
  const before = (await question.boundingBox())!.y;
  release();
  await expect.poll(() => page.locator(`#message-${answerId} iframe`).evaluate(frame => frame.getBoundingClientRect().height)).toBeGreaterThan(1900);
  await expect.poll(async () => Math.abs((await question.boundingBox())!.y - before)).toBeLessThan(3);
  expect(await view.evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight)).toBeGreaterThan(100);
  const fullHeight = await view.evaluate(element => element.scrollHeight);
  const mounted = await page.locator(`#message-${answerId} iframe`).elementHandle();
  await view.evaluate(element => { element.scrollTop = element.scrollHeight; });
  expect(await mounted!.evaluate(element => element.isConnected)).toBe(true);
  expect(await view.evaluate(element => element.scrollHeight)).toBe(fullHeight);
  await question.scrollIntoViewIfNeeded();
  await expect.poll(() => page.locator(`#message-${answerId} iframe`).evaluate(frame => frame.getBoundingClientRect().height)).toBeGreaterThan(1900);
  await expect.poll(() => view.evaluate(element => element.scrollHeight)).toBe(fullHeight);
});

test("reading position corrections preserve scroll input in the same frame", async ({ page }) => {
  await mockApi(page);
  const content = Array.from({ length: 35 }, (_, index) => `Policy detail ${index}.`).join("\n\n");
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
    { ...answer(), id: "latest", content, visualization_id: null, parts: [], citations: [] },
    { id: "question", role: "user", content: "Explain the exception", created_at: room.created_at },
    { ...answer(), content, visualization_id: null, parts: [], citations: [] },
  ], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  const question = page.getByText("Explain the exception", { exact: true });
  await question.evaluate(element => element.scrollIntoView({ block: "start" }));
  const view = page.getByRole("region", { name: "Conversation", exact: true });
  const bounds = (await view.boundingBox())!;
  await page.mouse.move(bounds.x + 12, bounds.y + bounds.height / 2);
  await page.mouse.wheel(0, -40);
  await view.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  const before = (await question.boundingBox())!.y;
  await view.evaluate(element => {
    element.scrollTop -= 80;
    element.querySelector<HTMLElement>("[data-read-anchor='text']")!.style.paddingBottom = "240px";
  });
  await expect.poll(async () => (await question.boundingBox())!.y - before).toBeCloseTo(80, 0);
});

test("visited views reuse their frames and evict distant views with saved controls intact", async ({ page }) => {
  await mockApi(page);
  const visuals = Array.from({ length: 8 }, (_, index) => {
    const visual = visualization();
    visual.id = (index + 3).toString(16).repeat(24);
    visual.activities[0].id = `view-${index}`;
    visual.activities[0].content = { ...visual.activities[0].content, initialHeight: 1400, css: `${visual.activities[0].content.css} main{min-height:1400px}` };
    return visual;
  });
  const reads = new Map<string, number>();
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [...visuals].reverse().map(visual => ({
    ...answer(), id: visual.id, visualization_id: visual.id, visualization_root_id: visual.id, parts: [{ type: "activity", id: visual.activities[0].id }],
  })), has_more: false } }));
  await page.route("**/api/v1/messages/*/visualization", route => {
    const visual = visuals.find(item => route.request().url().includes(item.id))!;
    if (route.request().method() === "PATCH") {
      const { state, activity_id } = route.request().postDataJSON();
      visual.view.state[activity_id] = state;
      visual.revision++;
      return route.fulfill({ json: { id: visual.id, revision: visual.revision, view: visual.view, updated_at: visual.updated_at } });
    }
    reads.set(visual.id, (reads.get(visual.id) ?? 0) + 1);
    return route.fulfill({ json: visual });
  });
  await page.goto(`/chat/${roomId}`);
  const latest = page.locator(`#message-${visuals.at(-1)!.id}`);
  await expect(latest.frameLocator("iframe").locator("output")).toHaveText("1200 USD");
  await latest.frameLocator("iframe").getByLabel("Period").selectOption("2024");
  await expect.poll(() => visuals.at(-1)!.view.state["view-7"]).toEqual({ period: "2024" });
  const mounted = await latest.locator("iframe").elementHandle();
  for (const visual of [...visuals].reverse().slice(1)) {
    const response = page.locator(`#message-${visual.id}`);
    await response.evaluate(element => element.scrollIntoView({ block: "start" }));
    await expect(response.frameLocator("iframe").locator("output")).toHaveText("1200 USD");
    await expect.poll(() => page.locator("iframe").count()).toBeLessThanOrEqual(4);
  }
  expect(await mounted!.evaluate(element => element.isConnected)).toBe(false);
  await latest.evaluate(element => element.scrollIntoView({ block: "start" }));
  await expect(latest.frameLocator("iframe").getByLabel("Period")).toHaveValue("2024");
  const reused = await latest.locator("iframe").elementHandle();
  const neighbor = page.locator(`#message-${visuals.at(-2)!.id}`);
  await neighbor.evaluate(element => element.scrollIntoView({ block: "start" }));
  await expect(neighbor.frameLocator("iframe").locator("output")).toHaveText("1200 USD");
  await latest.evaluate(element => element.scrollIntoView({ block: "start" }));
  expect(await reused!.evaluate(element => element.isConnected)).toBe(true);
  await expect(latest.frameLocator("iframe").getByLabel("Period")).toHaveValue("2024");
  expect(reads.get(visuals.at(-1)!.id)).toBe(1);
  visuals.at(-1)!.activities = [];
  visuals.at(-1)!.read_only = true;
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  const refreshed = page.waitForRequest(request => request.method() === "GET" && request.url().includes(`/messages/${visuals.at(-1)!.id}/visualization`));
  await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
  await refreshed;
  await expect(latest.getByText("This saved view is available as a source summary.", { exact: false })).toBeVisible();
  await expect(latest.locator("iframe")).toHaveCount(0);
  await page.goto("/account");
  await expect(page.locator("iframe")).toHaveCount(0);
});

for (const stored of [true, false]) {
  test(`a marker opens its page beside the answer with its own proof marked, ${stored ? "kept with the answer" : "found on first opening"}`, async ({ page }) => {
    // A full HD laptop at 150% scaling.
    await page.setViewportSize({ width: 1280, height: 560 });
    await mockApi(page);
    await mockPdf(page, ["Contents", "Staff get 25 days of leave. Managers approve it."]);
    const content = "Leave is 25 days [1]. Your manager approves it [1].";
    const proofs = [{ source: 1, quotes: ["Staff get 25 days of leave."] }, { source: 1, quotes: ["Managers approve it.", "Not on this page."] }];
    const citation = { ...visualization().citations[0], n: 1, filename: "Policy.pdf", page_start: 2, page_end: 2 };
    await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
      { ...answer(), visualization_id: null, parts: [{ type: "text", id: "text", text: content }], content, citations: [citation], proofs: stored ? proofs : null },
    ], has_more: false } }));
    let asked = 0;
    await page.route(`**/api/v1/messages/${answerId}/proof`, route => { asked++; return route.fulfill({ json: { proofs } }); });
    await page.goto(`/chat/${roomId}`);
    const markers = page.locator(`#message-${answerId}`).getByRole("button", { name: /^Source 1:/ });
    await markers.nth(1).click();
    const source = page.getByRole("complementary", { name: "Source: Policy.pdf", exact: true });
    const marks = source.locator('[data-page="2"] mark');
    await expect(marks.first()).toBeInViewport();
    await expect(marks).toHaveCount(1);
    await expect(page.getByRole("textbox", { name: "Your question" })).toBeInViewport();
    // Words the page's text doesn't hold, as on a scanned page, are quoted above it.
    await expect(source.getByText("Not on this page.", { exact: true })).toBeVisible();
    await source.getByRole("button", { name: "Close the source" }).click();
    await markers.nth(0).click();
    await expect(marks.first()).toBeInViewport();
    expect(asked).toBe(stored ? 0 : 1);
  });
}

for (const width of [1280, 390]) {
  test(`about a cited document asks one of its questions in the same chat at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width > 900 ? 560 : 844 });
    const state = await mockApi(page);
    state.document = { ...state.document, summary: "How leave is earned and approved.",
      questions: ["a", "b", "c", "d"].map((letter) => ({ en: `Question ${letter}?`, id: `Pertanyaan ${letter}?`, entities: [] })) };
    await mockPdf(page, ["Contents", "Staff get 25 days of leave."]);
    const content = "Leave is 25 days [1].";
    const citation = { ...visualization().citations[0], n: 1, filename: "Policy.pdf", page_start: 2, page_end: 2 };
    await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
      { ...answer(), visualization_id: null, parts: [{ type: "text", id: "text", text: content }], content, citations: [citation], proofs: [] },
    ], has_more: false } }));
    const runs: string[] = [];
    await page.route("**/api/copilotkit", route => {
      if (route.request().postDataJSON()?.method === "info") return route.fallback();
      runs.push(route.request().postData() ?? "");
      return route.fulfill({ status: 503, json: { error: "No chat run fixture" } });
    });
    await page.goto(`/chat/${roomId}`);
    await page.locator(`#message-${answerId}`).getByRole("button", { name: /^Source 1:/ }).first().click();
    const opened = width > 900 ? page.getByRole("complementary", { name: "Source: Policy.pdf", exact: true }) : page.getByRole("dialog");
    const pdf = opened.getByRole("document", { name: "Policy.pdf", exact: true });
    // The page is measured once the panel or pop-up has finished opening.
    await page.evaluate(() => Promise.all(document.getAnimations().map((animation) => animation.finished)));
    const before = await pdf.boundingBox();
    await opened.getByRole("button", { name: "About this document", exact: true }).click();
    const about = page.getByRole("dialog", { name: "About this document", exact: true });
    // The card opens over the page, which stays where it was.
    expect(await pdf.boundingBox()).toEqual(before);
    await expect(about.getByText("How leave is earned and approved.", { exact: true })).toBeVisible();
    // A few questions keep the page in view, and the link to the document's page stays reachable.
    await expect(about.getByRole("button", { name: /^Question/ })).toHaveCount(3);
    await expect(about.getByRole("link", { name: /Open the document's page/ })).toHaveAttribute("href", "/document/document");
    await about.getByRole("button", { name: "Question b?", exact: true }).click();
    await expect.poll(() => runs.some((body) => body.includes("Question b?"))).toBe(true);
    await expect(about).toHaveCount(0);
    expect(page.url()).toContain(`/chat/${roomId}`);
  });
}

for (const width of [1280, 390]) {
  test(`a worksheet citation names its cells as Excel references and offers the original at ${width}px`, async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.setViewportSize({ width, height: width > 900 ? 560 : 844 });
    await mockApi(page);
    let opened = false;
    await page.route("**/api/v1/documents/document/file-link?**", (route) => { opened = true; return route.fulfill({ status: 404 }); });
    const content = "18 construction workers died [1], and figures are provisional [2].";
    const source = visualization().citations[0];
    const citations = [
      { ...source, n: 1, filename: "Deaths.xlsx", worksheet: "Table 1", cell_range: "A7:G3079", cells: ["E2677", "F2677", "E2678", "F2678", "E2933"] },
      { ...source, n: 2, filename: "Deaths.xlsx", worksheet: "Notes", cell_range: "A12:B24" },
    ];
    await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
      { ...answer(), visualization_id: null, parts: [{ type: "text", id: "text", text: content }], content, citations, proofs: [] },
    ], has_more: false } }));
    await page.goto(`/chat/${roomId}`);
    await page.locator(`#message-${answerId}`).getByRole("button", { name: /^Source 1:/ }).first().click();
    const card = page.getByRole("dialog");
    // The card names the worksheet once and each range on its own, and a click copies it with its sheet for Go To.
    await expect(card.getByText("Table 1:", { exact: true })).toBeVisible();
    const ranges = card.getByRole("button", { name: /^Copy / });
    await expect(ranges).toHaveText(["E2677:F2678", "E2933"]);
    await ranges.first().click();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("'Table 1'!E2677:F2678");
    await expect(page.getByText("Copied 'Table 1'!E2677:F2678")).toBeVisible();
    await expect(card).toBeVisible();
    await expect(card.getByRole("button", { name: "Original spreadsheet" })).toBeVisible();
    await expect(card.getByRole("button", { name: /Open the page/ })).toHaveCount(0);
    await page.keyboard.press("Escape");
    // A passage names its own range.
    await page.locator(`#message-${answerId}`).getByRole("button", { name: /^Source 2:/ }).first().click();
    await expect(page.getByRole("dialog").getByRole("button", { name: "Copy 'Notes'!A12:B24" })).toHaveText("A12:B24");
    expect(opened).toBe(false);
    await expect(page.getByRole("complementary", { name: /^Source:/ })).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}

test("an answer numbers its sources 1, 2 in the order it cites them, wherever they show", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await mockApi(page);
  const content = "Deaths fell to 25 [27]. Figures are provisional [6].";
  const source = visualization().citations[0];
  const citations = [
    { ...source, n: 27, filename: "Deaths.xlsx", worksheet: "Table 1", cell_range: "A7:G3079" },
    { ...source, n: 6, filename: "Deaths.xlsx", worksheet: "Notes", cell_range: "A12:B24" },
  ];
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
    { ...answer(), visualization_id: null, parts: [{ type: "text", id: "text", text: content }], content, citations, proofs: [] },
  ], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  const message = page.locator(`#message-${answerId}`);
  await expect(message.getByRole("button", { name: /^Source 1: Deaths\.xlsx, Table 1$/ })).toHaveCount(2);
  await expect(message.getByRole("button", { name: /^Source 2: Deaths\.xlsx, Notes$/ })).toHaveCount(2);
  await expect(message.getByRole("group", { name: "Sources" })).toHaveText(/^1Deaths\.xlsxTable 12Deaths\.xlsxNotes$/);
  await expect(message.getByText(/27|\b6\b/)).toHaveCount(0);
  await message.getByRole("button", { name: "Copy the answer", exact: true }).click();
  // The system clipboard may end lines as Windows does.
  expect((await page.evaluate(() => navigator.clipboard.readText())).replace(/\r/g, "")).toBe(
    "Deaths fell to 25 [1]. Figures are provisional [2].\n\nSources:\n[1] Deaths.xlsx, Table 1\n[2] Deaths.xlsx, Notes",
  );
});

test("a spreadsheet's page counts its worksheets and offers the original instead of a PDF", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 560 });
  const state = await mockApi(page);
  state.document = { ...state.document, filename: "Deaths.xlsx", source_format: "xlsx", original_available: true, page_count: 2 };
  await page.goto("/document/document");
  await expect(page.getByText("2 worksheets", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "View PDF" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Original spreadsheet" })).toBeVisible();
});
