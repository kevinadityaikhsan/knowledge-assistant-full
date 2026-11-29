import assert from "node:assert/strict";

export const widths = [1440, 390];
export const rubric = {
  answers: "Answers the question as asked",
  emphasis: "Makes the prose's point the most visible thing",
  readability: "Can be read in five seconds",
  economy: "Nothing is repeated or unneeded",
  accuracy: "Correct form, complete marks, readable labels and correct units",
};

export function casePath(cases, target) {
  const path = [target];
  while (path[0].after) {
    const parent = cases.get(path[0].after);
    assert(parent && parent.space === target.space && !path.includes(parent), `${target.id}: invalid conversation`);
    path.unshift(parent);
  }
  return path;
}

export function streamStats(wire) {
  const events = wire.split(/\r?\n\r?\n/).flatMap((frame) => {
    const data = frame.split(/\r?\n/).filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trim());
    return data.length ? [JSON.parse(data.join("\n"))] : [];
  });
  const done = events.findLast((event) => event.type === "CUSTOM" && event.name === "done");
  assert(done?.value?.message_id, "The answer stream did not return a saved message ID.");
  return {
    messageId: done.value.message_id,
    answer_model_turns: events.filter((event) => event.type === "CUSTOM" && event.name === "status" && event.value?.step === "writing").length,
  };
}

function numbers(text, language = "en") {
  const clean = text.replace(/\[\d+\]|\]\([^)]*\)|\b(?:Table|Tabel|page|hlm\.?|p\.)\s+\d+(?:\.\d+)?/gi, "");
  return Array.from(clean.matchAll(/(?<![\p{L}\d])[-+−]?\d+(?:[.,]\d+)*(?:\/\d{2,4})?(?![\p{L}\d])/gu), ([number]) => {
    if (number.includes("/")) return number;
    const nonGrouping = number.match(/([.,])\d{1,2}$/)?.[1];
    const separator = nonGrouping ?? (language.startsWith("id") ? "," : ".");
    const decimal = number.replaceAll(separator === "." ? "," : ".", "").replace(separator, ".");
    return String(Number(decimal.replace("−", "-")));
  });
}

export function visualEvidence(visual) {
  const content = visual?.activities?.find((activity) => activity.activityType === "knowledge-figure")?.content;
  const views = content?.views ?? content?.blocks ?? (content ? [content] : []);
  const cells = new Map();
  const values = [];
  const facts = [];
  function read(node, source) {
    if (Array.isArray(node)) {
      for (const item of node) read(item, source);
    } else if (node && typeof node === "object") {
      source = node.source ?? source;
      if (node.sources?.length === 1) {
        const citation = visual?.citations?.find(({ n }) => n === node.sources[0]);
        if (citation) source = { document: citation.filename, page: citation.page_start, worksheet: citation.worksheet };
      }
      if (node.cell && source?.document) cells.set(JSON.stringify([source.document, source.page, source.worksheet, node.cell]), node.value);
      if (node.item_cells && source?.document) node.item_cells.forEach((cell, at) => {
        if (cell) cells.set(JSON.stringify([source.document, source.page, source.worksheet, cell]), node.items[at]);
      });
      for (const [index, cell] of (Array.isArray(node.cells) ? node.cells : []).entries()) {
        const coordinate = typeof cell === "string" ? cell : cell?.address;
        if (coordinate && source?.document) {
          const value = node.values?.[index] ?? node.text?.[index] ?? node.shown?.[index];
          cells.set(JSON.stringify([source.document, source.page, source.worksheet, coordinate]), value);
        }
      }
      for (const field of ["value", "values", "shown", "text", "delta_text", "periods", "label", "name"]) {
        const display = [node[field]].flat().filter((item) => typeof item === "number" || typeof item === "string");
        values.push(...display);
      }
      if (node.facts) facts.push(JSON.stringify(node.facts));
      for (const [key, value] of Object.entries(node)) if (key !== "facts") read(value, source);
    }
  }
  read(content);
  const form = views.length > 1 ? "overview" : views[0]?.form ?? views[0]?.kind ?? (visual ? "sandbox" : null);
  const emphasis = views.map((view) => view.emphasis ?? view.highlight ?? (view.items && view.series ? [
    ...view.series.filter((line) => line.emphasis).map((line) => line.name),
    ...view.items.filter((_, at) => view.series.some((line) => line.points?.[at]?.emphasis)),
  ] : view.kind === "bar" ? view.categories?.[0]?.label : null));
  return { form, state: content?.state ?? views[0]?.state ?? visual?.state ?? null, emphasis, facts, values, cells };
}

export function assess(spec, answer, evidence) {
  const findings = [];
  const allowed = spec.forms.length ? spec.forms : [null];
  if (!allowed.includes(evidence.form)) findings.push(`Expected ${allowed.map((form) => form ?? "prose").join(" or ")}, got ${evidence.form ?? "prose"}.`);
  if (evidence.form && evidence.form !== "sandbox" && !evidence.state?.task) findings.push("The saved visual does not declare its task.");
  if (evidence.state?.task && ![spec.task].flat().includes(evidence.state.task)) findings.push(`Unexpected saved task ${evidence.state.task}.`);
  if (spec.after && evidence.form && answer.visualization_parent_id === null) findings.push("The saved visual has no parent version.");
  for (const source of spec.sources ?? []) {
    if (!answer.citations?.some((item) => item.filename === source.document && item.page_start <= source.page && source.page <= item.page_end)) {
      findings.push(`Missing citation for ${source.document}, page ${source.page}.`);
    }
    for (const [cell, expected] of Object.entries(source.cells ?? {})) {
      if (!evidence.form) continue;
      const displayed = evidence.cells.get(JSON.stringify([source.document, source.page, source.sheet, cell]));
      if (!matchesCell(displayed, expected)) findings.push(`${source.sheet}!${cell} expected ${expected}, got ${displayed ?? "no bound value"}.`);
    }
  }
  const historyQuestion = spec.history?.map((turn) => turn.question).join(" ") ?? "";
  const cited = (answer.citations ?? []).map((item) => item.snippet ?? "").join(" ");
  const trusted = new Set([
    ...numbers(`${historyQuestion} ${spec.question}`, answer.language ?? "en"),
    ...numbers([cited, ...evidence.values, ...evidence.facts].join(" ")),
  ]);
  const untraceable = [...new Set(numbers(answer.content ?? "", answer.language ?? "en"))].filter((value) => !trusted.has(value));
  return { findings, prose_numbers_without_match: untraceable };
}

function matchesCell(displayed, expected) {
  if (typeof expected === "string") return displayed === expected;
  const matches = (value) => Number.isInteger(expected) ? value === expected : Math.abs(value - expected) < 0.050000001;
  if (typeof displayed === "number") return matches(displayed);
  return typeof displayed === "string" && numbers(displayed).some((value) => matches(Number(value)));
}

export function measureAnswer(node) {
  const groups = { prose: [], visual: [], sources: [] };
  const walk = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
  const chunks = new Map();
  while (walk.nextNode()) {
    const text = walk.currentNode;
    const element = text.parentElement;
    if (!text.textContent?.trim() || !element || element.closest("[aria-hidden=true]:not(svg, svg *), .sr-only, script, style")) continue;
    const range = document.createRange();
    range.selectNodeContents(text);
    if (!range.getClientRects().length || element.checkVisibility({ opacityProperty: true, visibilityProperty: true }) === false) continue;
    const source = element.closest('[role="group"][aria-label="Sources"]');
    const figure = element.closest("figure[data-figure]");
    const prose = element.closest('[data-read-anchor="text"]');
    const group = source ? "sources" : figure ? "visual" : prose ? "prose" : null;
    if (!group || (group === "prose" && element.closest("button"))) continue;
    const block = element.closest("p,li,td,th,h1,h2,h3,figcaption,small,button,span,text,tspan") ?? element;
    if (!chunks.has(block)) chunks.set(block, { group, text: "" });
    chunks.get(block).text += text.textContent;
  }
  for (const { group, text } of chunks.values()) groups[group].push(text.trim());
  const card = node.querySelector("figure[data-figure]");
  return {
    answer_height: Math.ceil(node.getBoundingClientRect().height),
    text_blocks: groups,
    figure_overflow: card ? Math.max(0, card.scrollWidth - card.clientWidth) : 0,
    page_overflow: Math.max(0, document.documentElement.scrollWidth - innerWidth),
  };
}

export function repetition(blocks, citations, language) {
  const counts = new Map();
  for (const text of [...blocks.prose, ...blocks.visual]) {
    for (const value of numbers(text, language)) counts.set(value, (counts.get(value) ?? 0) + 1);
  }
  const all = [...blocks.prose, ...blocks.visual, ...blocks.sources].join(" ").toLowerCase();
  const filenames = new Set(citations.map((source) => source.filename));
  return {
    repeated_numbers: Object.fromEntries([...counts].filter(([, count]) => count > 1)),
    repeated_sources: Object.fromEntries([...filenames].map((name) => [name, all.split(name.toLowerCase()).length - 1]).filter(([, count]) => count > 1)),
  };
}

export function summarize(cases) {
  const single = cases.filter(({ form }) => form && !["overview", "matrix", "sandbox"].includes(form));
  const median = (key) => {
    const values = single.map((entry) => entry[key]).filter(Number.isFinite).sort((a, b) => a - b);
    return values.length ? (values[Math.floor((values.length - 1) / 2)] + values[Math.floor(values.length / 2)]) / 2 : null;
  };
  return {
    captured: cases.filter((entry) => entry.layouts.length === widths.length).length,
    scored: cases.filter((entry) => entry.judge).length,
    single_views: single.length,
    median_answer_model_turns: median("answer_model_turns"),
    median_first_token_ms: median("first_token_ms"),
    median_total_ms: median("total_ms"),
    median_input_tokens: median("input_tokens"),
    median_answer_cost_usd: median("cost_usd"),
  };
}

const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

export function reviewPage(report) {
  const rows = report.cases.map((entry) => `<article id="${escape(entry.id)}">
    <h2>${escape(entry.id)}</h2><p>${escape(entry.question)}</p>
    <p>Expected ${escape((entry.forms?.length ? entry.forms : [null]).map((form) => form ?? "prose").join(" or "))}${entry.focus?.length ? ` · ${escape(entry.focus.join(", "))}` : ""}</p>
    <p>${entry.facts.map(escape).join(" ")}</p>
    ${entry.error ? `<p class="error">${escape(entry.error)}</p>` : ""}
    <div class="renders">${(entry.layouts ?? []).map((layout) => `<figure><figcaption>${layout.viewport} px · ${layout.answer_height} px answer</figcaption>
      <a href="${escape(layout.screenshot)}"><img src="${escape(layout.screenshot)}" loading="lazy" alt="Rendered answer at ${layout.viewport} pixels"></a>
      <p>${escape(entry.judge?.[layout.viewport]?.notes)}</p></figure>`).join("")}</div>
    <table><thead><tr><th>Criterion</th><th>Judge 1440</th><th>Judge 390</th><th>Your score</th></tr></thead>
      <tbody>${Object.entries(rubric).map(([key, criterion]) => `<tr><th scope="row">${escape(criterion)}</th>
        ${widths.map((width) => `<td>${escape(entry.judge?.[width]?.scores?.[key] ?? "–")}</td>`).join("")}
        <td><input type="number" min="0" max="5" aria-label="${escape(`${entry.id} · ${criterion}`)}" data-score="${escape(`${entry.id}-${key}`)}"></td></tr>`).join("")}</tbody></table>
    <details><summary>Evidence and measurements</summary><pre>${escape(JSON.stringify({ ...entry, message: undefined, visualization: undefined }, null, 2))}</pre></details>
  </article>`).join("\n");
  return `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Visual answer review</title><style>
  body{max-width:80rem;margin:2rem auto;padding:0 1rem;font:1rem/1.5 system-ui;color:#17212b;background:#f4f6f8}article{background:white;padding:1rem 1.5rem;margin:1rem 0;border:1px solid #d6dce2;border-radius:.5rem}.renders{display:grid;grid-template-columns:2fr 1fr;gap:1rem}figure{margin:0}img{max-width:100%;height:auto;border:1px solid #d6dce2}table{border-collapse:collapse;margin:1rem 0}td,th{border:1px solid #d6dce2;padding:.35rem .6rem;text-align:left}input{width:4rem;font:inherit}pre{white-space:pre-wrap;overflow-wrap:anywhere}.error{color:#9c2525}@media(max-width:700px){.renders{grid-template-columns:1fr}}
  </style><main><h1>Visual answer review</h1><p>${escape(report.label)} · Checkout ${escape(report.commit)} · ${report.cases.length} cases · ${escape(report.started_at)}</p>
  ${report.summary ? `<details><summary>Run measurements</summary><pre>${escape(JSON.stringify(report.summary, null, 2))}</pre></details>` : ""}
  <p>Rate each answer from 0 to 5. Open a screenshot at its original size to inspect it. Scores are saved in this browser.</p>
  <nav aria-label="Cases"><ol>${report.cases.map(({ id }) => `<li><a href="#${escape(id)}">${escape(id)}</a></li>`).join("")}</ol></nav>
  ${rows}</main><script>
  const prefix = ${JSON.stringify(`visual-answer:${report.started_at}:`)};
  for (const input of document.querySelectorAll('[data-score]')) {
    const key = prefix + input.dataset.score;
    try {
      input.value = localStorage.getItem(key) ?? '';
      input.addEventListener('change', () => { if (input.validity.valid) localStorage.setItem(key, input.value); });
    } catch { /* Local storage depends on the browser's file policy. */ }
  }
  </script></html>`;
}
