import { expect, test } from "@playwright/test";

import { mockApi, mockPdf } from "./fixtures";
import type { Visualization } from "../src/lib/visualizations";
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
      // The visual draws on these sources, and the prose cites source 2.
      visual.sources = [1, 3, 5, 8, 9, 12];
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
      await expect(response.getByText("Revenue by year", { exact: true })).toBeVisible();
      const sources = response.getByRole("group", { name: "Sources", exact: true });
      await expect(sources.getByRole("button")).toHaveCount(4);
      await expect(sources.getByRole("button", { name: "4 more cited sources" })).toBeVisible();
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
      const overflow = sources.getByRole("button", { name: "4 more cited sources" });
      await overflow.focus();
      await overflow.press("Enter");
      await expect(page.getByRole("button", { name: "Open source 5, p. 5" })).toBeVisible();
      // A list opened by pressing stays open while the pointer moves elsewhere.
      await page.mouse.move(5, 5);
      await page.waitForTimeout(400);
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

const UNCONFIRMED = "Check “600 mg Q12h” and 1 more on page 4 of Dosing guide.pdf: it was read from the page's picture alone.";

for (const width of [390, 1440]) test.describe(`${width}px words nothing confirmed`, () => {
  test.use({ viewport: { width, height: 900 }, hasTouch: width === 390, isMobile: width === 390 });
  test("proven words that only a page's picture shows are named under the answer and open", async ({ page }, testInfo) => {
    await mockApi(page);
    const cited = visualization().citations[0];
    const citations = [
      { ...cited, n: 1, document_id: "guide", filename: "Dosing guide.pdf", page_start: 4, page_end: 4, unconfirmed: true },
      { ...cited, n: 2, document_id: "policy", filename: "Policy.pdf", page_start: 2, page_end: 2, unconfirmed: true },
    ];
    const doubted = { ...answer(), visualization_id: null, content: "Dose [1] and rule [2].", parts: [{ type: "text", id: "text", text: "Dose [1] and rule [2]." }], citations, proofs: null };
    const clean = { ...doubted, id: "clean", content: "Rule [2].", parts: [{ type: "text", id: "text", text: "Rule [2]." }],
      citations: [{ ...citations[1], n: 2, unconfirmed: false }] };
    // The policy's passage holds an unconfirmed part, but the words its claim rests on are confirmed.
    const proofs = [
      { source: 1, quotes: [{ text: "600 mg Q12h", unconfirmed: true }, { text: "Give with food", unconfirmed: false }, { text: "300 mg Q12h", unconfirmed: true }] },
      { source: 2, quotes: [{ text: "Staff sign in", unconfirmed: false }] },
    ];
    const asked: string[] = [];
    const opened: number[] = [];
    await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [clean, doubted], has_more: false } }));
    await page.route("**/api/v1/messages/*/proof", route => {
      asked.push(new URL(route.request().url()).pathname.split("/").at(-2)!);
      return route.fulfill({ json: { proofs } });
    });
    await page.route("**/api/v1/documents/guide/file-link?**", route => {
      opened.push(Number(new URL(route.request().url()).searchParams.get("page")));
      return route.fulfill({ json: { url: "/fixture.pdf" } });
    });
    await page.goto(`/chat/${roomId}`);
    const response = page.locator(`#message-${answerId}`);
    const notice = response.getByRole("button", { name: UNCONFIRMED, exact: true });
    await expect(notice).toBeVisible();
    await expect(page.getByText(/read from the page's picture alone/)).toHaveCount(1);
    expect(asked).toEqual([answerId]);
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await response.screenshot({ path: testInfo.outputPath(`words-unconfirmed-${scheme}.png`) });
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (width === 390) await notice.tap();
    else await notice.click();
    await expect(width > 768
      ? page.getByRole("complementary", { name: "Source: Dosing guide.pdf", exact: true })
      : page.getByRole("dialog", { name: "Dosing guide.pdf", exact: true })).toBeVisible();
    await expect.poll(() => opened).toContain(4);
  });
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
    visual.sources = visual.citations.map((citation) => citation.n);
    const question = "How does the exception apply?";
    const content = Array.from({ length: 20 }, () => "A further explanation of the exception.").join("\n\n");
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
    await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
      { ...answer(), id: "latest", visualization_id: null, parts: [], content, citations: [] },
      { id: "question", role: "user", content: question, status: "completed", created_at: room.created_at },
      { ...answer(), content: "", citations: visual.citations, parts: [{ type: "activity", id: visual.activities[0].id }] },
    ], has_more: false } }));
    await page.route(`**/api/v1/messages/${answerId}/visualization`, async route => { await gate; await route.fulfill({ json: visual }); });
    await page.goto(`/chat/${roomId}`);
    const followingQuestion = page.getByText(question, { exact: true });
    await followingQuestion.evaluate(element => element.scrollIntoView({ block: "start" }));
    const view = page.getByRole("region", { name: "Conversation", exact: true });
    const bounds = (await view.boundingBox())!;
    await page.mouse.move(bounds.x + 12, bounds.y + bounds.height / 2);
    await page.mouse.wheel(0, -180);
    await view.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    const before = (await followingQuestion.boundingBox())!.y;
    release();
    const response = page.locator(`#message-${answerId}`);
    await expect(response.getByText("Revenue by year", { exact: true })).toBeAttached();
    await expect(response.getByRole("group", { name: "Sources", exact: true }).getByRole("button")).toHaveCount(count);
    await expect.poll(async () => Math.abs((await followingQuestion.boundingBox())!.y - before)).toBeLessThan(3);
  });
}

/** A visual whose chart is drawn at the given height. */
function tall(visual: Visualization, height: number) {
  const create = (visual.activities[0].content.operations as { createSurface: { components: Record<string, unknown>[] } }[])[0].createSurface;
  create.components[0].height = height;
}

test("loading an earlier visualization preserves the visible reading position", async ({ page }) => {
  await mockApi(page);
  const earlier = visualization();
  tall(earlier, 2000);
  const lastId = "444444444444444444444444";
  const last = visualization();
  last.id = lastId;
  last.activities[0].id = "call-latest-activity";
  tall(last, 1800);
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
  await expect.poll(() => page.locator(`#message-${lastId} [data-activity-id]`).evaluate(frame => frame.getBoundingClientRect().height)).toBeGreaterThan(1700);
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
  await expect.poll(() => page.locator(`#message-${answerId} [data-activity-id]`).evaluate(frame => frame.getBoundingClientRect().height)).toBeGreaterThan(1900);
  await expect.poll(async () => Math.abs((await question.boundingBox())!.y - before)).toBeLessThan(3);
  expect(await view.evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight)).toBeGreaterThan(100);
  const fullHeight = await view.evaluate(element => element.scrollHeight);
  const mounted = await page.locator(`#message-${answerId} [data-activity-id]`).elementHandle();
  await view.evaluate(element => { element.scrollTop = element.scrollHeight; });
  expect(await mounted!.evaluate(element => element.isConnected)).toBe(true);
  expect(await view.evaluate(element => element.scrollHeight)).toBe(fullHeight);
  await question.scrollIntoViewIfNeeded();
  await expect.poll(() => page.locator(`#message-${answerId} [data-activity-id]`).evaluate(frame => frame.getBoundingClientRect().height)).toBeGreaterThan(1900);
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

for (const stored of [true, false]) {
  test(`a marker opens its page beside the answer with its own proof marked, ${stored ? "kept with the answer" : "found on first opening"}`, async ({ page }) => {
    // A full HD laptop at 150% scaling.
    await page.setViewportSize({ width: 1280, height: 560 });
    await mockApi(page);
    await mockPdf(page, ["Contents", "Staff get 25 days of leave. Managers approve it."]);
    const content = "Leave is 25 days [1]. Your manager approves it [1].";
    const proofs = [{ source: 1, quotes: [{ text: "Staff get 25 days of leave.", before: "", after: "Managers approve it. Not on this" }] },
      { source: 1, quotes: [{ text: "Managers approve it.", before: "Staff get 25 days of leave.", after: "Not on this page." }, { text: "Not on this page.", before: "", after: "" }] }];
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
    // Words found neither in the page's text nor in its drawing are quoted above it.
    await expect(source.getByText("Not on this page.", { exact: true })).toBeVisible({ timeout: 30_000 });
    await source.getByRole("button", { name: "Close the source" }).click();
    await markers.nth(0).click();
    await expect(marks.first()).toBeInViewport();
    expect(asked).toBe(stored ? 0 : 1);
  });
}

test("a sentence a page break cuts is marked on both pages that print it, and quoted above neither", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await mockApi(page);
  await mockPdf(page, ["Contents", "The report informs. This", "allows the authorities to act. Next rule."]);
  const content = "The report lets the authorities act [1].";
  const parts = [{ text: "This", page: 2 }, { text: "allows the authorities to act.", page: 3 }];
  const quote = { text: "This allows the authorities to act.", before: "The report informs.", after: "Next rule.", page: 2, parts };
  const citation = { ...visualization().citations[0], n: 1, filename: "Policy.pdf", page_start: 2, page_end: 3 };
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
    { ...answer(), visualization_id: null, parts: [{ type: "text", id: "text", text: content }], content, citations: [citation], proofs: [{ source: 1, quotes: [quote] }] },
  ], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  await page.locator(`#message-${answerId}`).getByRole("button", { name: /^Source 1:/ }).first().click();
  const source = page.getByRole("complementary", { name: "Source: Policy.pdf", exact: true });
  await expect(source.locator('[data-page="2"] mark')).toHaveCount(1);
  await expect(source.locator('[data-page="3"] mark')).toHaveCount(1);
  await expect(source.getByText("On these pages it says", { exact: true })).toHaveCount(0);
});

test("a heading is marked where it stands, not in the sentence that holds its word, and a limit with its sign", async ({ page }) => {
  await mockApi(page);
  await mockPdf(page, ["Contents"], async (pdf) => {
    const sheet = pdf.addPage([595, 842]);
    ["Advice on how to avoid work-related deaths.", "Types of reportable injury", "Deaths", "All deaths to workers must be reported.", "> 3 x ULN: stop."]
      .forEach((text, index) => sheet.drawText(text, { x: 60, y: 700 - index * 100, size: 14 }));
  });
  const content = "Deaths are reported [1].";
  const quote = { text: "Deaths", before: "eaths. Types of reportable injury", after: "All deaths to workers must be re" };
  // A heading standing twice in its passage under the same words is quoted twice and marked once.
  const proofs = [{ source: 1, quotes: [quote, { ...quote }, { text: "> 3 x ULN: stop.", before: "", after: "" }] }];
  const citation = { ...visualization().citations[0], n: 1, filename: "Policy.pdf", page_start: 2, page_end: 2 };
  await page.route(`**/api/v1/chatrooms/${roomId}`, route => route.fulfill({ json: room }));
  await page.route(`**/api/v1/chatrooms/${roomId}/messages?**`, route => route.fulfill({ json: { items: [
    { ...answer(), visualization_id: null, parts: [{ type: "text", id: "text", text: content }], content, citations: [citation], proofs },
  ], has_more: false } }));
  await page.goto(`/chat/${roomId}`);
  await page.locator(`#message-${answerId}`).getByRole("button", { name: /^Source 1:/ }).first().click();
  const sheet = page.getByRole("complementary", { name: "Source: Policy.pdf", exact: true }).locator('[data-page="2"]');
  const marks = sheet.locator("mark");
  await expect(marks.first()).toBeInViewport();
  await expect(marks).toHaveCount(2);
  const [marked, limit, whole] = await Promise.all([marks.first().boundingBox(), marks.last().boundingBox(), sheet.boundingBox()]);
  expect(Math.abs((marked!.y + marked!.height / 2 - whole!.y) / whole!.height - (842 - 505) / 842)).toBeLessThan(0.015);
  // The sign opens its line at 60 points, and the first letter stands 12 points further.
  expect(Math.abs((limit!.x - whole!.x) / whole!.width - 60 / 595)).toBeLessThan(0.005);
});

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
