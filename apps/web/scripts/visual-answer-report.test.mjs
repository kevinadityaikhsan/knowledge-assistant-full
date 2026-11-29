import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { chromium } from "@playwright/test";
import { assess, casePath, measureAnswer, repetition, reviewPage, streamStats, visualEvidence } from "./visual-answer-report.mjs";

const cases = JSON.parse(await readFile(new URL("../../../evaluation/visual_answers.json", import.meta.url), "utf8"));
const byId = new Map(cases.map((spec) => [spec.id, spec]));

test("the sixteen cases define complete conversation paths", () => {
  assert.equal(cases.length, 16);
  assert.equal(byId.size, 16);
  for (const spec of cases) assert.equal(casePath(byId, spec).at(-1), spec);
  assert.deepEqual(casePath(byId, byId.get("absence-breakdown-table")).map((step) => step.id), ["absence-comparison", "absence-breakdown", "absence-breakdown-table"]);
  assert.deepEqual(casePath(byId, byId.get("attendance-topic-switch")).map((step) => step.id), ["absence-comparison", "attendance-topic-switch"]);
  assert.throws(() => casePath(byId, { id: "missing", after: "unknown" }), /invalid conversation/);
});

test("the stream counts answer turns and identifies the saved answer", () => {
  const frame = (event) => `data: ${JSON.stringify(event)}\r\n\r\n`;
  const custom = (name, value) => frame({ type: "CUSTOM", name, value });
  const writing = custom("status", { step: "writing" });
  const wire = `: ping\r\n\r\n${writing}${custom("status", { step: "visualizing" })}${writing}${frame({ type: "TEXT_MESSAGE_CONTENT", delta: "answer" })}${custom("done", { message_id: "saved" })}`;
  assert.deepEqual(streamStats(wire), { messageId: "saved", answer_model_turns: 2 });
  assert.throws(() => streamStats(writing), /saved message ID/);
});

test("a cell oracle fails when values are swapped or coordinates come from a different source", async () => {
  const spec = byId.get("absence-comparison");
  const content = JSON.parse(await readFile(new URL("../tests/visual-bar.json", import.meta.url), "utf8"));
  content.state = { task: "compare" };
  const answer = {
    content: "Special schools had the highest absence rate, 10.1% in 2018/19 [1]. The rate doubled by 2025.",
    citations: [{ filename: spec.sources[0].document, page_start: 2, page_end: 2, snippet: "Overall absence in 2018/19" }],
  };
  const figure = { activities: [{ activityType: "knowledge-figure", content }], citations: [{ ...answer.citations[0], n: 1, worksheet: "Table 1.1" }] };
  const evidence = visualEvidence(figure);
  assert.deepEqual(evidence.emphasis, [["Special schools"]]);
  assert.deepEqual(assess(spec, answer, evidence), { findings: [], prose_numbers_without_match: ["2025"] });
  [content.views[0].series[0].points[0].value, content.views[0].series[0].points[1].value] = [5.5, 10.1];
  assert.equal(assess(spec, answer, visualEvidence(figure)).findings.length, 2);
  figure.citations[0].worksheet = "Another worksheet";
  assert.equal(assess(spec, answer, visualEvidence(figure)).findings.length, 3);
});

test("a prose refusal is permitted for mixed units and numbers in citations are traceable", () => {
  const spec = byId.get("absence-mixed-units");
  const answer = { content: "Table 1.1 has counts and percentages, including 4,027 enrolments [1].", citations: [
    { filename: spec.sources[0].document, page_start: 2, page_end: 2, snippet: "4,027 enrolments" },
  ] };
  assert.deepEqual(assess(spec, answer, visualEvidence()), { findings: [], prose_numbers_without_match: [] });
});

test("DOM measurements keep visible text, count repeated values and sources, and escape report HTML", async () => {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 900 } });
    await page.setContent(`<div data-answer>
      <div data-read-anchor="text"><p>Rate <strong>10.1%</strong> [1]</p><span hidden>Hidden</span></div>
      <figure data-figure><svg width="100" height="25" aria-hidden="true"><text x="5" y="15">10.1</text></svg>
        <figcaption>Source Workbook.xlsx</figcaption></figure>
      <div role="group" aria-label="Sources"><button>Workbook.xlsx</button></div>
    </div>`);
    const layout = await page.locator("[data-answer]").evaluate(measureAnswer);
    assert.deepEqual(layout.text_blocks, { prose: ["Rate 10.1% [1]"], visual: ["10.1", "Source Workbook.xlsx"], sources: ["Workbook.xlsx"] });
    assert.deepEqual(repetition(layout.text_blocks, [{ filename: "Workbook.xlsx" }], "en"), {
      repeated_numbers: { "10.1": 2 }, repeated_sources: { "Workbook.xlsx": 2 },
    });
    const html = reviewPage({ label: "Example", commit: "abc", started_at: new Date().toISOString(), cases: [{ id: "demo", question: "<script>alert(1)</script>", facts: [] }] });
    assert(html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
    assert(!html.includes("<script>alert(1)</script>"));
  } finally {
    await browser.close();
  }
});
