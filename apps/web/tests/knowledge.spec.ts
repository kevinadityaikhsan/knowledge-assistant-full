import { expect, test } from "@playwright/test";

import { document as documentFixture, mockApi, mockPdf } from "./fixtures";

test("an open PDF keeps its reading position across focus and reconnect", async ({ page }) => {
  await mockApi(page);
  await mockPdf(page, Array.from({ length: 6 }, (_, index) => `Page ${index + 1}`));
  const links: string[] = [];
  page.on("request", (request) => { if (request.url().includes("/file-link")) links.push(request.url()); });
  await page.goto("/documents");
  await page.getByRole("button", { name: "Policy.pdf", exact: true }).click();
  await page.getByRole("button", { name: "View PDF", exact: true }).click();
  const reader = page.getByRole("document", { name: "Policy.pdf", exact: true });
  await expect(reader.getByText("Page 1", { exact: true })).toBeAttached();
  await reader.evaluate((element) => { element.scrollTop = 1500; });
  await page.evaluate(() => {
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("offline"));
    window.dispatchEvent(new Event("online"));
  });
  await page.waitForTimeout(400);
  expect(links).toHaveLength(1);
  expect(await reader.evaluate((element) => element.scrollTop)).toBe(1500);
});

for (const width of [390, 1440]) {
  test(`a fact opens its page with its exact words marked at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    await mockPdf(page, ["Contents", "Claims have a limit of USD 100 a day."]);
    await page.route("**/api/v1/spaces/finance/facts?**", (route) => route.fulfill({ json: [{
      id: "fact", force: "statement", action: "is", value: "USD 100", constraints: [], based_on: null, statement: "The limit is USD 100.", quotes: [{ text: "a limit of USD 100" }], titles: [],
      document_id: "document", filename: "Policy.pdf", page: 2, subject: { id: "claim", name: "Claim", type: "concept" }, object: null,
    }] }));
    await page.goto("/explore/facts?space=finance");
    await page.getByRole("button", { name: "Policy.pdf, page 2" }).click();
    const reader = page.getByRole("document", { name: "Policy.pdf", exact: true });
    const sheet = reader.locator('[data-page="2"]');
    const mark = sheet.locator("mark");
    await expect(mark).toBeInViewport();
    const [marked, line] = await Promise.all([mark.boundingBox(), sheet.getByText("Claims have a limit of USD 100 a day.").boundingBox()]);
    expect(marked!.x).toBeGreaterThan(line!.x + 10);
    expect(marked!.width).toBeLessThan(line!.width * 0.75);
    expect(Math.abs(marked!.y - line!.y)).toBeLessThan(4);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}

test("document failures show an error and retry without claiming there are no documents", async ({ page }) => {
  const state = await mockApi(page);
  state.failure = "documents";
  await page.goto("/documents");
  const active = page.getByRole("region", { name: "Active", exact: true });
  await expect(active.getByRole("alert")).toContainText("temporarily unavailable");
  await expect(page.getByText("No active documents yet.", { exact: true })).toHaveCount(0);
  state.failure = "";
  await active.getByRole("button", { name: "Try again" }).click();
  await expect(active.getByRole("button", { name: "Policy.pdf", exact: true })).toBeVisible();
  await expect(active.getByRole("alert")).toHaveCount(0);
});

test("a failed list refresh keeps the previous documents visible", async ({ page }) => {
  const state = await mockApi(page);
  await page.goto("/documents");
  const active = page.getByRole("region", { name: "Active", exact: true });
  await expect(active.getByRole("button", { name: "Policy.pdf", exact: true })).toBeVisible();
  state.failure = "documents";
  await active.getByRole("switch", { name: "Use Policy.pdf in answers" }).click();
  await expect(active.getByRole("alert")).toContainText("temporarily unavailable");
  await expect(active.getByRole("button", { name: "Policy.pdf", exact: true })).toBeVisible();
});

test("a failed facts request is distinct from an empty result", async ({ page }) => {
  const state = await mockApi(page);
  state.failure = "facts";
  await page.goto("/explore/facts?space=finance");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("temporarily unavailable");
  await expect(page.getByText("No facts yet. They appear once documents in this space are indexed.", { exact: true })).toHaveCount(0);
  state.failure = "";
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("No facts yet. They appear once documents in this space are indexed.", { exact: true })).toBeVisible();
});

test("facts are narrowed by the forces the documents hold, and by words", async ({ page }) => {
  await mockApi(page);
  const asked: URLSearchParams[] = [];
  await page.route("**/api/v1/spaces/finance/facts?**", (route) => {
    const params = new URL(route.request().url()).searchParams;
    asked.push(params);
    return route.fulfill({ json: ["Report injuries.", "Keep the accident book."].map((statement, index) => ({
      id: `fact-${index}`, force: "obligation", action: "reports", value: null, constraints: [], based_on: null, statement, quotes: [{ text: statement }], titles: [],
      document_id: "document", filename: "Policy.pdf", page: 1, subject: { id: "employer", name: "Employer", type: "group" }, object: null,
    })) });
  });
  await page.goto("/explore/facts?space=finance");
  const kinds = page.getByRole("group", { name: "Kinds of fact" });
  await expect(kinds.getByRole("button")).toHaveText(["All 3", "Must do 2", "Statements 1"]);
  await expect(page.getByRole("region", { name: "Employer", exact: true }).getByRole("listitem")).toHaveCount(2);
  await kinds.getByRole("button", { name: /^Must do/ }).click();
  await expect(page).toHaveURL(/force=obligation/);
  await expect.poll(() => asked.at(-1)!.getAll("force")).toEqual(["obligation"]);
  await page.getByRole("searchbox", { name: "Search facts" }).fill("injuries");
  await expect.poll(() => asked.at(-1)!.get("q")).toBe("injuries");
});

test("related documents render without expanding the filtered graph", async ({ page }) => {
  await mockApi(page);
  await page.goto("/document/document");
  await expect(page.getByRole("heading", { name: "Shares entities with" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Related policy.pdf" })).toHaveAttribute("href", "/document/related");
  await expect(page.getByText("2 shared", { exact: true })).toBeVisible();
});

test("a failed map request is not reported as missing knowledge", async ({ page }) => {
  const state = await mockApi(page);
  state.failure = "graph";
  await page.goto("/explore/map?space=finance");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("temporarily unavailable");
  await expect(page.getByText("No entities yet.", { exact: false })).toHaveCount(0);
});

test("a changed predecessor requires fresh replacement confirmation", async ({ page }) => {
  const state = await mockApi(page);
  const predecessor = (id: string) => ({ id, filename: `${id}.pdf`, status: "indexed" as const,
    uploaded_by: documentFixture.uploaded_by, indexed_at: documentFixture.processing.finished_at });
  state.document = { ...documentFixture, status: "pending_review", would_replace: [predecessor("version-1")] };
  const approvals: unknown[] = [];
  await page.route("**/api/v1/documents/document/approve", async (route) => {
    approvals.push(route.request().postDataJSON());
    if (approvals.length === 1) {
      state.document = { ...state.document, would_replace: [predecessor("version-2")] };
      return route.fulfill({ status: 409, json: { error: { code: "REPLACE_CONFIRMATION_REQUIRED",
        message: "Confirm the current version.", details: { replaces: state.document.would_replace } } } });
    }
    state.document = { ...state.document, status: "queued" };
    return route.fulfill({ json: state.document });
  });
  await page.goto("/documents");
  await page.getByRole("button", { name: "Policy.pdf", exact: true }).click();
  const dialog = page.getByRole("dialog");
  const approve = dialog.getByRole("button", { name: "Approve", exact: true });
  const confirm = dialog.getByRole("checkbox", { name: "Replace the current version once this one is indexed" });
  await expect(approve).toBeDisabled();
  await confirm.check();
  await approve.click();
  await expect(dialog.getByText(/version-2\.pdf/)).toBeVisible();
  await expect(confirm).not.toBeChecked();
  await expect(approve).toBeDisabled();
  await confirm.check();
  await approve.click();
  await expect.poll(() => approvals.length).toBe(2);
  expect(approvals).toEqual([
    { replace_confirmed: true, replacement_ids: ["version-1"] },
    { replace_confirmed: true, replacement_ids: ["version-2"] },
  ]);
});

test("a spreadsheet's facts name their worksheet wherever they are shown", async ({ page }) => {
  await mockApi(page);
  const subject = { id: "entity-0", name: "Provisional figures", type: "concept" };
  const place = { document_id: "book", filename: "Injuries.xlsx", page: 3, worksheet: "Notes" };
  const fact = { id: "fact", force: "statement", action: "is", value: "2027", constraints: [], based_on: null, statement: "The figures are finalised in 2027.",
    quotes: [{ text: "finalised in 2027" }], titles: [], ...place, subject, object: null, space_id: "finance" };
  await page.route("**/api/v1/search?**", (route) => route.fulfill({ json: { documents: [], topics: [], facts: [fact] } }));
  await page.route("**/api/v1/spaces/finance/facts?**", (route) => route.fulfill({ json: [fact] }));
  await page.route("**/api/v1/spaces/finance/entities/entity-0", (route) => route.fulfill({ json: {
    ...subject, space_id: "finance", aliases: [], facts: [fact], questions: [],
    documents: [{ document_id: "book", filename: "Injuries.xlsx", places: [{ page: 3, worksheet: "Notes" }, { page: 4, worksheet: "Table 1" }] }] } }));
  const source = page.getByRole("main").getByRole("button", { name: "Injuries.xlsx, worksheet Notes", exact: true });
  for (const [path, count] of [["search?q=figures", 1], ["facts?space=finance", 1], ["map?space=finance&entity=entity-0", 2]] as const) {
    await page.goto(`/explore/${path}`);
    await expect(source).toHaveCount(count);
    await expect(source.last()).toContainText("Notes");
    await expect(page.getByRole("main").getByText(/\bp\. \d/)).toHaveCount(0);
  }
  await expect(page.getByRole("button", { name: "Injuries.xlsx, worksheet Table 1", exact: true })).toHaveText("Table 1");
});

for (const width of [390, 1440]) test.describe(`${width}px a fact nothing confirmed`, () => {
  test.use({ viewport: { width, height: 900 }, hasTouch: width === 390, isMobile: width === 390 });
  test("a table fact shows its titles, names the words nothing confirmed and opens its page at its quotes", async ({ page }, testInfo) => {
    await mockApi(page);
    const subject = { id: "entity-0", name: "Linezolid", type: "concept" };
    const fact = { id: "fact", force: "statement", action: "is", value: "600 mg Q12h", constraints: [{ operand: "", operator: "eq", value: "CRRT" }], based_on: null,
      statement: "Linezolid is given at 600 mg every 12 hours on CRRT.",
      quotes: [{ text: "600 mg Q12h", before: "Linezolid (PO/IV)", after: "", unconfirmed: true }], titles: ["Linezolid (PO/IV)", "CRRT"],
      document_id: "guide", filename: "Dosing guide.pdf", page: 5, subject, object: null, space_id: "finance" };
    const opened: number[] = [];
    await page.route("**/api/v1/spaces/finance/facts?**", (route) => route.fulfill({ json: [fact] }));
    await page.route("**/api/v1/documents/guide/file-link?**", (route) => {
      opened.push(Number(new URL(route.request().url()).searchParams.get("page")));
      return route.fulfill({ json: { url: "/fixture.pdf" } });
    });
    await page.goto("/explore/facts?space=finance");
    const notice = page.getByRole("button", {
      name: "Check “600 mg Q12h” on page 5 of Dosing guide.pdf: it was read from the page's picture alone.", exact: true });
    await expect(notice).toBeVisible();
    await expect(page.getByRole("main").getByText("Table titles: Linezolid (PO/IV) · CRRT", { exact: true })).toBeVisible();
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await page.getByRole("main").screenshot({ path: testInfo.outputPath(`fact-unconfirmed-${scheme}.png`) });
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (width === 390) await notice.tap();
    else await notice.click();
    await expect.poll(() => opened).toContain(5);
  });
});

test("a fact's quote shows the words and signs its page prints", async ({ page }) => {
  await mockApi(page);
  const subject = { id: "entity-0", name: "Current assets", type: "concept" };
  const fact = { id: "fact", force: "statement", action: "is part of", value: null, constraints: [], based_on: null, statement: "Current assets are assets.",
    quotes: [{ text: "> 5 mg per day Ada / Tidak *) |Z| <ULN LAPORAN_KEUANGAN 2*500" }], titles: [],
    document_id: "document", filename: "Policy.pdf", page: 4, subject, object: null };
  await page.route("**/api/v1/spaces/finance/entities/entity-0", (route) => route.fulfill({ json: {
    ...subject, space_id: "finance", aliases: [], facts: [fact], documents: [], questions: [] } }));
  await page.goto("/explore/map?space=finance&entity=entity-0");
  await expect(page.locator("main aside blockquote")).toHaveText(
    "“> 5 mg per day Ada / Tidak *) |Z| <ULN LAPORAN_KEUANGAN 2*500”");
});

test("a fact reads its conditions as bounds, names what sets it and stands under its force", async ({ page }) => {
  await mockApi(page);
  const subject = { id: "entity-0", name: "First-aider", type: "group" };
  const rules = { id: "rules", name: "First-Aid Regulations 1981", type: "work" };
  const fact = { id: "fact", force: "recommendation", action: "be available", value: "At least one", statement: "At least one first-aider should be available for every 50 employed.",
    constraints: [{ operand: "How many employees do you have?", operator: "gt", value: "50" }, { operand: "", operator: "eq", value: "Higher-hazard" }],
    based_on: rules, quotes: [{ text: "At least one" }], titles: [], document_id: "document", filename: "Policy.pdf", page: 7, subject, object: null };
  await page.route("**/api/v1/spaces/finance/entities/entity-0", (route) => route.fulfill({ json: {
    ...subject, space_id: "finance", kind: "first-aid personnel", aliases: [], facts: [fact], documents: [], questions: [] } }));
  await page.goto("/explore/map?space=finance&entity=entity-0");
  const panel = page.locator("main aside");
  await expect(panel.getByText("Advised", { exact: false }).first()).toBeVisible();
  await expect(panel.getByText("Holds when: How many employees do you have?: more than 50 · Higher-hazard", { exact: true })).toBeVisible();
  await expect(panel.getByText("Set by First-Aid Regulations 1981", { exact: true })).toBeVisible();
});

for (const width of [390, 768, 1024, 1440]) {
  test(`graph labels stay inside their canvas at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await mockApi(page);
    await page.addInitScript(() => {
      const original = CanvasRenderingContext2D.prototype.strokeText;
      const observed: { text: string; fits: boolean }[] = [];
      Object.assign(window, { graphLabels: observed });
      CanvasRenderingContext2D.prototype.strokeText = function (text, x, y, maxWidth) {
        if (this.canvas.closest('[role="application"]')) {
          const box = this.canvas.getBoundingClientRect();
          if (box.width > 0) observed.push({ text, fits: x >= 0 && x + this.measureText(text).width <= box.width + 1 });
        }
        original.call(this, text, x, y, maxWidth);
      };
    });
    await page.goto("/explore/facts?space=finance");
    const explore = page.getByRole("navigation", { name: "Explore", exact: true });
    await explore.getByRole("link", { name: "Map", exact: true }).click();
    await expect(page).toHaveURL(/\/explore\/map\?space=finance$/);
    await expect(explore.getByRole("link", { name: "Map", exact: true })).toHaveAttribute("aria-current", "page");
    await expect(explore.getByRole("link", { name: "Search", exact: true })).toHaveAttribute("href", "/explore/search");
    await expect(page.getByRole("application", { name: /Knowledge graph/ })).toBeVisible();
    await expect.poll(() => page.evaluate(() =>
      (window as unknown as { graphLabels: unknown[] }).graphLabels.length)).toBeGreaterThan(0);
    const result = await page.evaluate(() => {
      const labels = (window as unknown as { graphLabels: { text: string; fits: boolean }[] }).graphLabels;
      return { clipped: labels.filter((label) => !label.fits), overflow: document.documentElement.scrollWidth > innerWidth };
    });
    expect(result).toEqual({ clipped: [], overflow: false });
    if (width < 1024) {
      await expect(page.locator("main aside")).toHaveCount(0);
      await page.getByRole("group", { name: "View", exact: true }).getByRole("button", { name: "Details", exact: true }).click();
      await expect(page.locator("main aside")).toBeVisible();
    }
  });
}

test("a document page follows its processing until it is indexed", async ({ page }) => {
  const state = await mockApi(page);
  state.document = { ...documentFixture, status: "processing" };
  let reads = 0;
  await page.route("**/api/v1/documents/document", (route) => {
    reads += 1;
    if (reads > 1) state.document = { ...documentFixture, status: "indexed" };
    return route.fallback();
  });
  await page.goto("/document/document");
  await expect.poll(() => reads, { timeout: 10_000 }).toBeGreaterThan(1);
  await expect(page.getByRole("link", { name: "Ask about this document" }).first()).toBeVisible();
});

test("the graph keyboard cursor survives its entity leaving a refreshed graph", async ({ page }) => {
  await mockApi(page);
  const errors: Error[] = [];
  page.on("pageerror", (error) => errors.push(error));
  let refreshed = false;
  await page.route("**/api/v1/spaces/finance/graph?**", (route) => refreshed
    ? route.fulfill({ json: { nodes: Array.from({ length: 5 }, (_, index) => ({ id: `other-${index}`, name: `Other entity ${index}`,
      type: "concept", degree: 1, document_ids: ["document"] })), edges: [], documents: [{ id: "document", filename: "Policy.pdf" }] } })
    : route.fallback());
  await page.goto("/explore/map?space=finance");
  const canvas = page.getByRole("application", { name: /Knowledge graph/ });
  await canvas.focus();
  await canvas.press("ArrowDown");
  await expect(page.getByText(/^Long entity name number \d+, concept, \d+ facts$/)).toBeAttached();
  // The cached graph goes stale after ten seconds, so returning to the tab reads it again.
  refreshed = true;
  await page.waitForTimeout(10_500);
  const reread = page.waitForResponse((response) => response.url().includes("/spaces/finance/graph"));
  await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
  await reread;
  await expect(page.getByText(/^Long entity name number \d+, concept/)).toHaveCount(0);
  await canvas.press("Enter");
  expect(errors).toEqual([]);
});

test("a document's graph preview and the graph page each request their own graph", async ({ page }) => {
  await mockApi(page);
  const asked: string[] = [];
  await page.route("**/api/v1/spaces/finance/graph?**", (route) => {
    asked.push(new URL(route.request().url()).search);
    return route.fallback();
  });
  await page.goto("/document/document");
  await expect.poll(() => asked).toEqual(["?document_id=document&limit=80"]);
  await page.getByRole("link", { name: "Explore in graph" }).click();
  // The graph page asks for the whole document graph rather than reusing the preview's 80 nodes.
  await expect.poll(() => asked).toEqual(["?document_id=document&limit=80", "?document_id=document"]);
});

for (const width of [390, 1440]) {
  test(`a new version shows each change in both versions' words at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const state = await mockApi(page);
    const long = `Removal is a serious sanction. ${"Parents are told on the same day. ".repeat(20)}Pupils are never locked in.`;
    state.document = { ...documentFixture, changes: {
      previous: { id: "old", filename: "Policy.pdf", indexed_at: "2026-10-01T00:00:00Z" },
      items: [
        { kind: "changed", summary: "Claims are due in 14 days instead of 30.", before: "Claim in 30 days.", after: "Claim in 14 days.", page: 1 },
        { kind: "removed", summary: "Isolation rooms are no longer described.", before: "Schools can use isolation rooms.", after: null, page: 12 },
        { kind: "added", summary: "Removal from the classroom has its own rules.", before: null, after: long, page: 1 },
      ],
      compared_at: "2026-10-27T00:00:00Z",
    } };
    await page.goto("/document/document");
    const changes = page.getByRole("region", { name: "What changed in this version" });
    await expect(changes.getByText("“Claim in 30 days.”")).toBeVisible();
    // A removed rule is on a page of the previous version, which the open document does not have.
    const removed = changes.getByRole("listitem").filter({ hasText: "Isolation rooms" });
    await expect(removed.getByText("was on p. 12")).toBeVisible();
    await expect(removed.getByRole("button")).toHaveCount(0);
    const wording = changes.getByRole("group").filter({ hasText: "Removal is a serious sanction." });
    const folded = (await wording.boundingBox())!.height;
    await wording.getByText("Show all").click();
    await expect(wording.getByText("Show less")).toBeVisible();
    expect((await wording.boundingBox())!.height).toBeGreaterThan(folded);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    if (process.env.SHOTS) for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      await changes.screenshot({ path: `${process.env.SHOTS}/changes-${width}-${colorScheme}.png` });
    }
  });
}

for (const width of [390, 1440]) {
  test(`an upload can replace a document of another name at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    const names = ["Attendance - August 2024.pdf", "Behaviour in schools - February 2024.pdf", "Example risk assessment for a warehouse with a long name - November 2019.pdf"];
    const indexed = names.map((filename, index) => ({ ...documentFixture, id: `old-${index}`, filename }));
    const sent: string[] = [];
    await page.route("**/api/v1/documents?**", (route) => {
      const number = Number(new URL(route.request().url()).searchParams.get("page"));
      // The second page holds the last document, as a space can hold more than one page of them.
      return route.fulfill({ json: { items: number === 1 ? indexed.slice(0, 2) : indexed.slice(2), page: number, page_size: 2, total: 3 } });
    });
    await page.route("**/api/v1/documents", (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      sent.push(route.request().postDataBuffer()!.toString());
      const { uploaded_by, processing } = documentFixture;
      return route.fulfill({ status: 201, json: { ...documentFixture, id: "new", filename: "Behaviour_in_schools_2026.pdf", status: "pending_review",
        would_replace: [{ id: "old-1", filename: names[1], status: "indexed", uploaded_by, indexed_at: processing.finished_at }] } });
    });
    await page.goto("/documents");
    await page.locator('input[type="file"]').first().setInputFiles(
      [{ name: "Behaviour_in_schools_2026.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF fixture") }]);
    const dialog = page.getByRole("dialog", { name: "Upload documents" });
    const choice = dialog.getByRole("combobox", { name: "Document that Behaviour_in_schools_2026.pdf replaces" });
    await expect(choice).toContainText("Only a document with the same name");
    await choice.click();
    await expect(page.getByRole("option")).toHaveText(["Only a document with the same name", names[1], names[0], names[2]]);
    if (process.env.SHOTS) for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      await page.screenshot({ path: `${process.env.SHOTS}/replaces-${width}-${colorScheme}.png` });
    }
    await page.getByRole("option", { name: names[1] }).click();
    // Another space holds other documents, so the choice starts again.
    await dialog.getByRole("radio", { name: "HR" }).or(dialog.getByRole("button", { name: "HR" })).first().click();
    await expect(choice).toContainText("Only a document with the same name");
    await choice.click();
    await page.getByRole("option", { name: names[1] }).click();
    await dialog.getByRole("button", { name: "Upload file" }).click();
    await expect(dialog.getByText(`replaces ${names[1]} when approved`)).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Approve and replace" })).toBeVisible();
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatch(/name="replaces"\s+old-1/);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });
}
