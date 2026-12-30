import { expect, type Page, test } from "@playwright/test";
import type { PDFDocument } from "pdf-lib";

import { surer } from "../src/lib/drawn-words";
import { inColumns, type Word, wordBoxes } from "../src/lib/pdf-quotes";
import type { Quote } from "../src/lib/types";
import { mockApi, mockPdf } from "./fixtures";

const SCALE = 3;
const LANDSCAPE = [
  "The supervisor checks each ladder for damage and records the result before anyone climbs it.",
  "Chemicals are kept in a locked cupboard, away from drains, food and any source of ignition.",
  "Petugas memeriksa alat pemadam api ringan dan mencatat hasilnya pada kartu pemeriksaan.",
];

/** The marks of one quote among the words read. */
function marks(lines: Word[][], quote: Quote) {
  return wordBoxes(lines, [quote])[0].boxes;
}

function line(text: string, top: number): Word[] {
  return text.split(" ").map((word, index) => ({ text: word, box: { left: index * 10, top, width: 9, height: 2 } }));
}

test("a quote is marked on each line it covers, from its first word to its last", () => {
  const lines = [line("Staff report an accident", 10), line("to the office in writing.", 14)];
  expect(marks(lines, { text: "an accident to the office" })).toEqual([
    { left: 20, top: 10, width: 19, height: 2 }, { left: 0, top: 14, width: 29, height: 2 },
  ]);
});

test("a misread letter still finds its sentence, and a different number never does", () => {
  const misread = [line("The empIoyer reports the accident", 10), line("within 24 hours", 14)];
  expect(marks(misread, { text: "The employer reports the accident within 24 hours" })).toHaveLength(2);
  expect(marks(misread, { text: "The employer reports the accident within 48 hours" })).toEqual([]);
  expect(marks(misread, { text: "The employer pays the hospital within 24 hours" })).toEqual([]);
  expect(marks([], { text: "Anything" })).toEqual([]);
});

test("words that stand more than once are marked where the words around them agree, also when some are misread", () => {
  const lines = [line("Advice helps to avoid deaths and injuries", 10), line("Types of reportabIe injury", 14), line("Deaths", 18), line("All deaths must be reported", 22)];
  const heading = { text: "Deaths", before: "Types of reportable injury", after: "All deaths must be reported" };
  expect(marks(lines, heading)).toEqual([{ left: 0, top: 18, width: 9, height: 2 }]);
});

test("a reading that misses a heading where it stands gives way to one that holds it there", () => {
  const heading = { text: "Deaths", before: "Types of reportable injury", after: "Report each one at once" };
  const under = [line("Types of reportable injury", 14), line("Report each one at once", 22)];
  const missed = wordBoxes([line("Advice helps to avoid deaths and injuries", 10), ...under], [heading])[0];
  const held = wordBoxes([under[0], line("Deaths", 18), under[1]], [heading])[0];
  const nowhere = wordBoxes([line("Deats", 18)], [heading])[0];
  expect(missed.boxes.length).toBeGreaterThan(0);
  expect(surer(missed, held)).toBe(held);
  expect(surer(held, missed)).toBe(held);
  expect(surer(missed, nowhere)).toBe(missed);
  expect(surer(nowhere, missed)).toBe(missed);
  // A quote with no words around it is sure wherever it is read.
  const alone = wordBoxes([line("Deaths", 18)], [{ text: "Deaths" }])[0];
  expect(surer(alone, held)).toBe(alone);
});

test("words that nothing around them tells apart are marked at every place", () => {
  const lines = [line("Supervisor", 10), line("Wear gloves", 14), line("Supervisor", 18)];
  expect(marks(lines, { text: "Supervisor" }).map(({ top }) => top)).toEqual([10, 18]);
  // Each end a misread place could have is one place.
  expect(marks([line("The supervisor checks every ladder for damagc", 10)], { text: "The supervisor checks every ladder for damage." })).toHaveLength(1);
});

test("a table cell's wrapped lines follow each other, not the next cell's", () => {
  const cell = (text: string, left: number, top: number): Word[] => text.split(" ").map((word, index) => ({
    text: word, box: { left: left + index * 8, top, width: 7, height: 2 },
  }));
  // The cells stand side by side, and their lines were read by height.
  const read = [
    cell("Rubber gloves", 0, 10), cell("Batteries charged", 40, 10.2), cell("are used.", 0, 12.4), cell("in a vented bay.", 40, 12.6),
    cell("Another row far below.", 0, 30),
  ];
  const quotes = [{ text: "Rubber gloves are used." }, { text: "Batteries charged in a vented bay." }];
  expect(wordBoxes(read, quotes).flatMap(({ boxes }) => boxes)).toEqual([]);
  const placed = wordBoxes(inColumns(read), quotes).flatMap(({ boxes }) => boxes);
  expect(placed.map(({ left, top }) => [left, top])).toEqual([[0, 10], [0, 12.4], [40, 10.2], [40, 12.6]]);
});

/** Adds a page holding only a picture of these lines, as a scanner makes it. */
async function scan(page: Page, pdf: PDFDocument, lines: { text: string; y: number }[], { width = 595, height = 842, size = 13, sideways = false } = {}) {
  const picture = await page.evaluate(({ lines, width, height, size, sideways, scale }) => {
    const canvas = document.createElement("canvas");
    canvas.width = width * scale;
    canvas.height = height * scale;
    const pen = canvas.getContext("2d")!;
    pen.fillStyle = "white";
    pen.fillRect(0, 0, canvas.width, canvas.height);
    pen.fillStyle = "black";
    pen.font = `${size * scale}px serif`;
    if (sideways) pen.transform(0, -1, 1, 0, 0, canvas.height);
    for (const { text, y } of lines) pen.fillText(text, 60 * scale, y * scale);
    return canvas.toDataURL("image/png");
  }, { lines, width, height, size, sideways, scale: SCALE });
  pdf.addPage([width, height]).drawImage(await pdf.embedPng(picture), { x: 0, y: 0, width, height });
}

async function openFact(page: Page, quote: string) {
  await page.route("**/api/v1/spaces/finance/facts?**", (route) => route.fulfill({ json: [{
    id: "fact", force: "statement", action: "is", value: "x", constraints: [], based_on: null, statement: "A fact.", quotes: [{ text: quote }], titles: [],
    document_id: "document", filename: "Policy.pdf", page: 2, subject: { id: "claim", name: "Claim", type: "concept" }, object: null,
  }] }));
  await page.goto("/explore/facts?space=finance");
  await page.getByRole("button", { name: "Policy.pdf, page 2" }).click();
  return page.getByRole("document", { name: "Policy.pdf", exact: true }).locator('[data-page="2"]');
}

for (const width of [390, 1440]) {
  test(`a scanned page marks the quoted line where it is drawn at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);
    await mockPdf(page, ["Contents"], (pdf) => scan(page, pdf, [
      { text: "Pengusaha wajib membayar upah tenaga kerja setiap bulan.", y: 120 },
      { text: "Pengusaha wajib melaporkan kecelakaan dalam waktu 24 jam.", y: 600 },
      { text: "Setiap laporan disimpan di kantor selama lima tahun.", y: 640 },
    ]));
    const sheet = await openFact(page, "Pengusaha wajib melaporkan kecelakaan dalam waktu 24 jam.");
    await expect(page.getByText("Finding the quoted words on this page…")).toBeVisible();
    const mark = sheet.locator("mark");
    await expect(mark).toBeInViewport({ timeout: 30_000 });
    await expect(mark).toHaveCount(1);
    const [marked, whole] = await Promise.all([mark.boundingBox(), sheet.boundingBox()]);
    const middle = (marked!.y + marked!.height / 2 - whole!.y) / whole!.height;
    expect(Math.abs(middle - 596 / 842)).toBeLessThan(0.01);
    expect(Math.abs((marked!.x - whole!.x) / whole!.width - 60 / 595)).toBeLessThan(0.01);
    await expect(page.getByText("Finding the quoted words on this page…")).toHaveCount(0);
    await expect(page.getByText("On this page it says")).toHaveCount(0);
  });
}

test("a landscape scan in small print is read as sharply as an upright one", async ({ page }) => {
  await mockApi(page);
  await mockPdf(page, ["Contents"], (pdf) => scan(page, pdf, LANDSCAPE.map((text, index) => ({ text, y: 100 + index * 60 })), { width: 842, height: 595, size: 6 }));
  for (const quote of LANDSCAPE) {
    const sheet = await openFact(page, quote);
    await expect(sheet.locator("mark").first(), quote).toBeInViewport({ timeout: 10_000 });
  }
});

test("a marked line comes into view however soon the browser draws its next frame", async ({ page }) => {
  // On a busy computer a frame can come before React has drawn the marks.
  await page.addInitScript(() => {
    window.requestAnimationFrame = (callback) => { queueMicrotask(() => callback(performance.now())); return 0; };
  });
  await mockApi(page);
  await mockPdf(page, ["Contents"], (pdf) => scan(page, pdf, [{ text: LANDSCAPE[0], y: 800 }]));
  const sheet = await openFact(page, LANDSCAPE[0]);
  await expect(sheet.locator("mark").first()).toBeInViewport({ timeout: 10_000 });
});

test("a page printed sideways marks its quoted line along the page", async ({ page }) => {
  await mockApi(page);
  await mockPdf(page, ["Contents"], (pdf) => scan(page, pdf, LANDSCAPE.map((text, index) => ({ text, y: 200 + index * 60 })), { sideways: true }));
  const sheet = await openFact(page, LANDSCAPE[1]);
  const mark = sheet.locator("mark");
  await expect(mark).toBeVisible({ timeout: 30_000 });
  const [marked, whole] = await Promise.all([mark.boundingBox(), sheet.boundingBox()]);
  expect(marked!.height).toBeGreaterThan(marked!.width * 10);
  expect(Math.abs((marked!.x + marked!.width / 2 - whole!.x) / whole!.width - 256 / 595)).toBeLessThan(0.01);
  expect(Math.abs((marked!.y + marked!.height - whole!.y) / whole!.height - (842 - 60) / 842)).toBeLessThan(0.01);
});

test("words typed into a form's field are marked inside it", async ({ page }) => {
  await mockApi(page);
  await mockPdf(page, ["Contents"], async (pdf) => {
    const sheet = pdf.addPage([595, 842]);
    sheet.drawText("Name of the responsible person", { x: 60, y: 500, size: 12 });
    const field = pdf.getForm().createTextField("responsible");
    field.setText("Margaret Holloway, warehouse manager");
    field.addToPage(sheet, { x: 60, y: 460, width: 400, height: 26, borderWidth: 1 });
  });
  const sheet = await openFact(page, "Margaret Holloway, warehouse manager");
  const mark = sheet.locator("mark");
  await expect(mark).toBeInViewport({ timeout: 30_000 });
  const [marked, whole] = await Promise.all([mark.boundingBox(), sheet.boundingBox()]);
  const middle = (marked!.y + marked!.height / 2 - whole!.y) / whole!.height;
  expect(middle).toBeGreaterThan((842 - 486) / 842);
  expect(middle).toBeLessThan((842 - 460) / 842);
});

test("a page that can't be read shows its quotes above it", async ({ page }) => {
  await mockApi(page);
  await mockPdf(page, ["Contents"], (pdf) => scan(page, pdf, [{ text: "Leave is approved by the manager.", y: 400 }]));
  await page.route("**/ocr-assets/*.traineddata.gz", (route) => route.abort());
  const sheet = await openFact(page, "Leave is approved by the manager.");
  await expect(page.getByText("On this page it says")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Leave is approved by the manager.", { exact: true })).toBeVisible();
  await expect(sheet.locator("mark")).toHaveCount(0);
});

test("a fact whose quote the next page prints is marked on each page", async ({ page }) => {
  await mockApi(page);
  await mockPdf(page, ["Contents", "An engineer must report a fitting that could cause:", "a leakage of gas."]);
  await page.route("**/api/v1/spaces/finance/facts?**", (route) => route.fulfill({ json: [{
    id: "fact", force: "obligation", action: "reports", value: null, constraints: [], based_on: null, statement: "An engineer reports a leaking fitting.",
    quotes: [{ text: "An engineer must report a fitting that could cause:", page: 2 }, { text: "a leakage of gas.", page: 3 }], titles: [],
    document_id: "document", filename: "Policy.pdf", page: 2, subject: { id: "engineer", name: "Engineer", type: "group" }, object: null,
  }] }));
  await page.goto("/explore/facts?space=finance");
  await page.getByRole("button", { name: "Policy.pdf, page 2" }).click();
  const viewer = page.getByRole("document", { name: "Policy.pdf", exact: true });
  await expect(viewer.locator('[data-page="2"] mark')).toHaveCount(1, { timeout: 30_000 });
  await expect(viewer.locator('[data-page="3"] mark')).toHaveCount(1);
  await expect(page.getByText(/On th(is page|ese pages) it says/)).toHaveCount(0);
});
