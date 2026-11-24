import { expect, test } from "@playwright/test";

import { document as documentFixture, mockApi } from "./fixtures";

test("an open PDF keeps its reading position across focus and reconnect", async ({ page }) => {
  await mockApi(page);
  let links = 0;
  await page.route("**/api/v1/documents/document/file-link?**", (route) => route.fulfill({ json: { url: `/preview-file?link=${++links}` } }));
  await page.route("**/preview-file?**", (route) => route.fulfill({ contentType: "text/html", body: '<button onclick="this.textContent=\'Page 11\'">Page 1</button>' }));
  await page.goto("/documents");
  await page.getByRole("button", { name: "Policy.pdf", exact: true }).click();
  await page.getByRole("button", { name: "View PDF", exact: true }).click();
  const frame = page.frameLocator('iframe[title="Policy.pdf"]');
  await frame.getByRole("button", { name: "Page 1", exact: true }).click();
  await page.evaluate(() => {
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("offline"));
    window.dispatchEvent(new Event("online"));
  });
  await page.waitForTimeout(400);
  expect(links).toBe(1);
  await expect(frame.getByRole("button", { name: "Page 11", exact: true })).toBeVisible();
  await page.getByRole("dialog").filter({ has: page.locator("iframe") }).getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "View PDF", exact: true }).click();
  await expect(page.locator('iframe[title="Policy.pdf"]')).toHaveAttribute("src", "/preview-file?link=2");
});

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

test("rules failures are distinct from an empty result", async ({ page }) => {
  const state = await mockApi(page);
  state.failure = "facts";
  await page.goto("/graph/finance?view=rules");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("temporarily unavailable");
  await expect(page.getByText("Nothing here matches.", { exact: true })).toHaveCount(0);
  await expect(page.getByText("0 facts", { exact: true })).toHaveCount(0);
  state.failure = "";
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("Nothing here matches.", { exact: true })).toBeVisible();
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
  await page.goto("/graph/finance?view=map");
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

test("fact quotes show the passage's words without its Markdown marks", async ({ page }) => {
  await mockApi(page);
  const subject = { id: "entity-0", name: "Current assets", type: "concept" };
  const fact = { id: "fact", predicate: "part_of", value: null, condition: null, statement: "Current assets are assets.",
    quote: "## Balance\n| **AKTIVA** | | *Aktiva Lancar* |\n|:---|---|\n> see LAPORAN_KEUANGAN `p. 4` _note_",
    document_id: "document", filename: "Policy.pdf", page: 4, subject, object: null };
  await page.route("**/api/v1/spaces/finance/entities/entity-0", (route) => route.fulfill({ json: {
    ...subject, space_id: "finance", aliases: [], facts: [fact], documents: [], questions: [] } }));
  await page.goto("/graph/finance?entity=entity-0");
  await expect(page.locator("main aside blockquote")).toHaveText(
    "“Balance AKTIVA Aktiva Lancar see LAPORAN_KEUANGAN p. 4 note”");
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
    await page.goto("/graph/finance");
    const views = page.getByRole("group", { name: "View", exact: true });
    if (width < 1024) await expect(views.getByRole("button", { name: "Rules", exact: true })).toHaveAttribute("aria-pressed", "true");
    await views.getByRole("button", { name: "Map", exact: true }).click();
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
      await views.getByRole("button", { name: "Details", exact: true }).click();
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
  await page.goto("/graph/finance?view=map");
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
