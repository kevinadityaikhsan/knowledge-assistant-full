import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium, expect, request } from "@playwright/test";

if (!process.argv.includes("--live")) throw new Error("Pass --live to run billable visualization checks.");
const root = new URL("../../../", import.meta.url);
process.loadEnvFile(fileURLToPath(new URL(".env", root)));
const fileArg = process.argv.find((arg) => arg.startsWith("--file="))?.slice(7) ?? "evaluation/visual_answers.json";
const maxCost = Number(process.argv.find((arg) => arg.startsWith("--max-cost="))?.slice(11) ?? "1.40");
const withJudge = process.argv.includes("--judge");
const manifest = JSON.parse(await readFile(new URL("evaluation/corpus.json", root), "utf8"));
const all = JSON.parse(await readFile(new URL(fileArg, root), "utf8"));
const chosen = process.argv.filter((arg) => arg.startsWith("--case=")).map((arg) => arg.slice(7));
const cases = chosen.length ? all.filter((spec) => chosen.includes(spec.id)) : all;
assert(cases.length, "No visualization case matches --case.");
const output = new URL(".work/visualization-evaluation/", root);
await mkdir(output, { recursive: true });
const base = "http://localhost:3000/api/v1";
const report = { suite: fileArg, max_cost_usd: maxCost, cases: [], errors: [], cost_usd: 0, judge_cost_usd: 0 };
const rooms = [];
let auth, admin, qa, browser, userId;
let spaceIds;

async function api(client, method, path, data) {
  const response = await client[method](base + path, { data, timeout: 240_000 });
  assert(response.ok(), `${method} ${path}: ${response.status()}`);
  return response.status() === 204 ? null : response.json();
}

const normalized = (text) => text.toLowerCase().replace(/[.,\s]/g, "");
const NUMBERS = /\b\d+(?:[.,]\d+)?%?\b/g;

function extractNumbers(text) {
  const norm = (text ?? "").replace(/(?<!\d)(\d+),(\d{1,2})(?!\d)/g, "$1.$2");
  return [...norm.matchAll(NUMBERS)].map((m) => m[0].replace(/%$/, "").replace(/,/g, ""));
}

async function fetchTraceSources(question) {
  try {
    const res = await fetch("http://localhost:5000/api/2.0/mlflow/traces?experiment_ids=1&max_results=8");
    if (!res.ok) return "";
    const traces = (await res.json()).traces ?? [];
    const hit = traces.find((t) => {
      const meta = Object.fromEntries((t.request_metadata ?? []).map((m) => [m.key, m.value]));
      return (meta["mlflow.traceInputs"] ?? "").includes(question.slice(0, 60));
    });
    if (!hit?.request_id) return "";
    const artRes = await fetch(`http://localhost:5000/ajax-api/2.0/mlflow/get-trace-artifact?request_id=${hit.request_id}`);
    if (!artRes.ok) return "";
    const spans = (await artRes.json()).spans ?? [];
    const gen = spans.find((s) => s.name === "generate");
    return String(gen?.attributes?.["mlflow.spanOutputs"] ?? "");
  } catch {
    return "";
  }
}

function untraceableNumbers(prose, question, visualContent, citations, historyText = "", traceSources = "") {
  const cleanedProse = (prose ?? "").replace(/\[\d+\]/g, " ");
  const allowed = new Set([
    ...extractNumbers(question),
    ...extractNumbers(historyText),
    ...extractNumbers(traceSources),
    ...extractNumbers(JSON.stringify(visualContent ?? {})),
    ...extractNumbers((citations ?? []).map((c) => `${c.snippet ?? ""} ${c.filename ?? ""} ${c.page_start ?? ""}`).join(" ")),
  ]);
  return [...new Set(extractNumbers(cleanedProse).filter((num) => !allowed.has(num)))];
}

async function measureAnswerDom(response, citations) {
  const dom = await response.evaluate((node) => {
    const rect = node.getBoundingClientRect();
    const blocks = [...node.querySelectorAll("p, li, figcaption, h1, h2, h3, h4")]
      .map((el) => (el.textContent ?? "").trim())
      .filter(Boolean);
    const prose = [...node.querySelectorAll('[data-read-anchor="text"] p, [data-read-anchor="text"] li')]
      .map((el) => (el.textContent ?? "").trim())
      .join(" ")
      .replace(/\[\d+\]/g, " ")
      .replace(/\b(?:19|20)\d{2}[/-](?:\d{2}|\d{4})\b/g, " ");
    const figure = (node.querySelector("figure[data-figure]")?.textContent ?? "")
      .replace(/\[\d+\]/g, " ")
      .replace(/\b(?:19|20)\d{2}[/-](?:\d{2}|\d{4})\b/g, " ");
    const proseNums = [...prose.matchAll(/\b\d+(?:[.,]\d+)?%?\b/g)].map((m) => m[0]);
    const repeatedValues = [...new Set(proseNums.filter((n) => figure.includes(n)))];
    return {
      answer_height_px: Math.round(rect.height),
      fits_viewport_900: rect.height <= 900,
      text_block_count: blocks.length,
      repeated_values: repeatedValues,
    };
  });
  const cardCounts = new Map();
  for (const c of citations ?? []) {
    const key = `${c.filename}::${c.worksheet || `p.${c.page_start}`}`;
    cardCounts.set(key, (cardCounts.get(key) ?? 0) + 1);
  }
  const repeatedSources = [...cardCounts.entries()].filter(([, n]) => n > 1).map(([k, n]) => `${k} (x${n})`);
  return { ...dom, repeated_sources: repeatedSources };
}

async function judgeScreenshot(spec, answer, pngPath, history) {
  const key = process.env.LITELLM_KEY_EVALUATION || process.env.LITELLM_MASTER_KEY;
  if (!withJudge || !key) return null;
  if (report.cost_usd + report.judge_cost_usd >= maxCost) return { skipped: "budget" };
  const image = (await readFile(pngPath)).toString("base64");
  const prior = history.length ? `Conversation before this turn:\n${history.map((h) => `- Q: ${h.q}\n  A: ${h.a}`).join("\n")}\n` : "";
  const expectedVisual = spec.expected_visual !== undefined ? spec.expected_visual : spec.visual;
  const prompt = [
    "Score this rendered assistant answer on five criteria from 0 to 5 as JSON with keys: answers_question, makes_point_visible, five_second_read, nothing_repeated, no_chart_errors, notes.",
    "Rubric:",
    "- answers_question: Directly answers the question (considering conversation context and expected task/focus) with accurate facts.",
    "- makes_point_visible: When a visual is expected, the visual makes the key comparison/trend/breakdown clear at a glance. When expected_visual is false (prose-only), score 5 if prose communicates the answer cleanly without an unnecessary chart.",
    "- five_second_read: Fits comfortably without clutter, truncated text, or dense walls of prose.",
    "- nothing_repeated: Prose states the takeaway without echoing every chart value or repeating duplicate source cards.",
    "- no_chart_errors: Correct units/percent signs, clean non-overlapping axis labels, accurate sorting/encoding. Score 5 for prose-only answers with no chart errors.",
    prior,
    `Question: ${spec.question}`,
    `Expected: visual=${expectedVisual}, task=${JSON.stringify(spec.expected_task ?? null)}, form=${JSON.stringify(spec.expected_form ?? null)}, focus=${JSON.stringify(spec.expected_focus ?? [])}`,
    `Prose: ${answer.content}`,
  ].filter(Boolean).join("\n");
  const res = await fetch("http://localhost:4000/v1/chat/completions", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
    body: JSON.stringify({
      model: "judge",
      reasoning_effort: "low",
      response_format: { type: "json_object" },
      messages: [{
        role: "user",
        content: [
          { type: "text", text: prompt },
          { type: "image_url", image_url: { url: `data:image/png;base64,${image}` } },
        ],
      }],
    }),
  });
  if (!res.ok) return { error: `HTTP ${res.status}` };
  const headerCost = Number(res.headers.get("x-litellm-response-cost"));
  const data = await res.json();
  const usage = data.usage ?? {};
  const cost = Number.isFinite(headerCost) && headerCost > 0
    ? headerCost
    : ((usage.prompt_tokens ?? 0) * 0.5 + (usage.completion_tokens ?? 0) * 2.5) / 1_000_000;
  report.judge_cost_usd += cost;
  try { return JSON.parse(data.choices?.[0]?.message?.content ?? "{}"); }
  catch { return { raw: data.choices?.[0]?.message?.content ?? "" }; }
}

function escapeHtml(text) {
  return String(text ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function renderReviewPage(data) {
  const cards = data.cases.map((entry) => {
    const imgs = (entry.screenshots ?? []).map((file) => `<figure style="margin:0"><figcaption style="font-size:12px;color:#555">${escapeHtml(file)}</figcaption><img src="${escapeHtml(file)}" style="max-width:100%;border:1px solid #ddd;border-radius:8px" /></figure>`).join("");
    const meta = `turns ${entry.turns ?? "-"} | tools ${(entry.tool_steps ?? []).join(",") || "none"} | elapsed ${entry.elapsed_ms}ms | first_token ${entry.first_token_ms ?? "-"}ms | in ${entry.input_tokens ?? "-"} | out ${entry.output_tokens ?? "-"} | $${(entry.cost_usd ?? 0).toFixed(4)} | height ${entry.dom?.answer_height_px ?? "-"}px | blocks ${entry.dom?.text_block_count ?? "-"} | dup_sources ${(entry.dom?.repeated_sources ?? []).join(", ") || "none"} | untraceable ${(entry.untraceable_numbers ?? []).join(", ") || "none"}`;
    const fails = entry.failures?.length ? `<p style="color:#b91c1c"><strong>Checks failed:</strong> ${escapeHtml(entry.failures.join("; "))}</p>` : "";
    const scores = entry.judge ? `<pre style="background:#f6f6f6;padding:8px;border-radius:6px">${escapeHtml(JSON.stringify(entry.judge, null, 2))}</pre>` : "";
    return `<section style="border:1px solid #ddd;border-radius:12px;padding:16px;margin:16px 0"><h2 style="margin:0 0 8px">${escapeHtml(entry.id)} (${escapeHtml(entry.form ?? entry.kind ?? "prose")})</h2><p><strong>Q:</strong> ${escapeHtml(entry.question)}</p><p><strong>Prose:</strong> ${escapeHtml(entry.prose)}</p><p style="font-size:12px;color:#555">${escapeHtml(meta)}</p>${fails}${entry.state ? `<details><summary>Saved visual state</summary><pre>${escapeHtml(JSON.stringify(entry.state, null, 2))}</pre></details>` : ""}${scores}<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px;margin-top:12px">${imgs}</div></section>`;
  }).join("\n");
  const totalCost = (data.cost_usd + data.judge_cost_usd).toFixed(4);
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Visual Answer Review</title><style>body{font-family:system-ui,sans-serif;max-width:1440px;margin:0 auto;padding:24px;color:#111}</style></head><body><h1>Visual Answer Review (${escapeHtml(data.suite)})</h1><p>Cases: ${data.cases.length} | Answer cost: $${data.cost_usd.toFixed(4)} | Judge cost: $${data.judge_cost_usd.toFixed(4)} | Total: $${totalCost}</p>${cards}</body></html>`;
}

try {
  auth = await request.newContext();
  const signed = await api(auth, "post", "/auth/login", { email: process.env.FIRST_ADMIN_EMAIL, password: process.env.FIRST_ADMIN_PASSWORD });
  admin = await request.newContext({ extraHTTPHeaders: { Authorization: `Bearer ${signed.access_token}` } });
  const catalog = await api(admin, "get", "/spaces");
  spaceIds = Object.fromEntries(Object.entries(manifest.spaces).map(([key, name]) => {
    const space = catalog.find((entry) => entry.name.toLowerCase() === name.toLowerCase());
    assert(space, `Knowledge space is missing: ${name}`);
    return [key, space.id];
  }));
  const email = "visualization-evaluation@example.com";
  const name = "Visualization evaluation";
  let user = (await api(admin, "get", `/users?q=${email}`)).items.find((item) => item.email === email);
  let temporary;
  if (user) {
    assert(user.name === name && user.role === "user" && !user.is_active, "Evaluation account is in use or has unexpected ownership.");
    userId = user.id;
    const todaySpent = Number(user.usage_today?.cost_usd ?? 0);
    await api(admin, "patch", `/users/${userId}`, { is_active: true, daily_cost_limit_usd: +(todaySpent + maxCost).toFixed(4) });
    temporary = await api(admin, "post", `/users/${userId}/reset-password`, {});
  } else {
    temporary = await api(admin, "post", "/users", { email, name, group_id: "default" });
    user = temporary.user;
    userId = user.id;
    await api(admin, "patch", `/users/${userId}`, { daily_cost_limit_usd: maxCost });
  }
  const setup = await request.newContext();
  const initial = await api(setup, "post", "/auth/login", { email, password: temporary.temporary_password });
  const password = randomBytes(24).toString("base64url");
  const changed = await setup.post(base + "/me/password", { headers: { Authorization: `Bearer ${initial.access_token}` }, data: { current_password: temporary.temporary_password, new_password: password } });
  assert.equal(changed.status(), 204);
  const login = await api(setup, "post", "/auth/login", { email, password });
  await setup.dispose();
  qa = await request.newContext({ extraHTTPHeaders: { Authorization: `Bearer ${login.access_token}` } });
  await api(qa, "patch", "/me/memories/settings", { enabled: false });
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce", colorScheme: "light" });
  await api(context.request, "post", "/auth/login", { email, password });
  const page = await context.newPage();
  page.on("pageerror", (error) => report.errors.push(error.message));
  const cdp = await context.newCDPSession(page);
  let room, previous;
  const byCase = new Map();
  let turnSteps = [];
  page.on("response", async (res) => {
    if (!res.url().includes("/api/copilotkit")) return;
    try {
      const body = await res.text();
      for (const m of body.matchAll(/"step"\s*:\s*"(writing|querying|visualizing)"/g)) turnSteps.push(m[1]);
    } catch {}
  });
  for (const spec of cases) {
    if (report.cost_usd + report.judge_cost_usd >= maxCost) {
      report.errors.push(`Stopped before ${spec.id}: cost limit $${maxCost.toFixed(2)} reached.`);
      break;
    }
    let history = [];
    if (spec.follows && byCase.has(spec.follows)) {
      const parent = byCase.get(spec.follows);
      if (!room || room.id !== parent.room.id) {
        room = parent.room;
        await page.goto(`http://localhost:3000/chat/${room.id}`);
      }
      previous = parent.answer;
      history = [...parent.history];
    } else if (!room || spec.fresh) {
      room = await api(qa, "post", "/chatrooms", { title: spec.id, space_ids: [spaceIds[spec.space]] });
      rooms.push(room.id);
      previous = null;
      await page.goto(`http://localhost:3000/chat/${room.id}`);
    }
    const target = previous;
    turnSteps = [];
    if (spec.adjust) {
      assert(target?.visualization_id, "The selected answer has no visualization.");
      await page.locator(`#message-${target.id}`).getByRole("button", { name: "Adjust", exact: true }).first().click();
      await expect(page.getByText("Adjusting the selected view", { exact: true })).toBeVisible();
    }
    if (spec.force) await page.getByRole("button", { name: "Visualize", exact: true }).click();
    await page.getByRole("textbox", { name: "Your question" }).fill(spec.question);
    const started = Date.now();
    await page.getByRole("button", { name: "Send question" }).click();
    // The first visual is a drawn figure or a sandbox frame, whichever the answer streams.
    const firstVisual = page.locator("[data-answer]").last().locator("figure[data-figure], iframe").first()
      .waitFor({ timeout: 240_000 }).then(() => Date.now() - started, () => null);
    await expect(page.getByRole("button", { name: "Send question" })).toBeVisible({ timeout: 240_000 });
    const answer = (await api(qa, "get", `/chatrooms/${room.id}/messages?limit=4`)).items.find((message) => message.role === "assistant");
    const failures = [];
    const check = (cond, msg) => { if (!cond) failures.push(msg); };
    const turns = turnSteps.filter((s) => s === "writing").length || 1;
    const toolSteps = turnSteps.filter((s) => s !== "writing");
    const result = {
      id: spec.id,
      question: spec.question,
      prose: answer?.content ?? "",
      room_id: room.id,
      message: answer,
      turns,
      tool_steps: toolSteps,
      elapsed_ms: Date.now() - started,
      first_token_ms: answer?.latency?.first_token_ms ?? null,
      total_ms: answer?.latency?.total_ms ?? null,
      first_visual_ms: await Promise.race([firstVisual, Promise.resolve(null)]),
      input_tokens: answer?.usage?.input_tokens ?? 0,
      output_tokens: answer?.usage?.output_tokens ?? 0,
      cost_usd: answer?.usage?.cost_usd ?? 0,
      layouts: [],
      screenshots: [],
      failures,
    };
    report.cases.push(result);
    report.cost_usd += result.cost_usd;
    check(answer && answer.status === "completed", "answer did not complete");
    const expectedVisual = spec.expected_visual !== undefined ? spec.expected_visual : spec.visual;
    if (expectedVisual !== null && expectedVisual !== undefined) check(!!answer?.visualization_id === expectedVisual, `expected visual=${expectedVisual}, got ${!!answer?.visualization_id}`);
    if (spec.adjust) check(answer?.visualization_parent_id === (spec.parent ? target.id : null), "incorrect edit lineage");
    if (spec.carries_visual === false) check(!answer?.visualization_parent_id, "topic switch carried prior visual");
    for (const source of spec.sources ?? []) {
      const ok = (answer?.citations ?? []).some((c) => c.filename === source.document && (!source.page || (c.page_start <= source.page && c.page_end >= source.page)));
      check(ok, `missing source ${source.document}${source.page ? `:${source.page}` : ""}`);
    }
    const response = page.locator(`#message-${answer.id}`);
    let content = answer?.content ?? "";
    let visualContent = null;
    if (answer?.visualization_id) {
      result.visualization = await api(qa, "get", `/messages/${answer.id}/visualization`);
      const fig = result.visualization.activities.find((item) => item.activityType === "knowledge-figure");
      result.kind = fig ? "figure" : "sandbox";
      visualContent = fig?.content ?? null;
      result.form = visualContent?.form ?? null;
      result.state = visualContent?.state ?? null;
      if (spec.renderer) check(result.kind === spec.renderer, `expected renderer ${spec.renderer}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    result.dom = await measureAnswerDom(response, answer?.citations);
    const traceSources = await fetchTraceSources(spec.question);
    result.untraceable_numbers = untraceableNumbers(answer?.content, spec.question, visualContent, answer?.citations, history.map((h) => `${h.q} ${h.a}`).join(" "), traceSources);
    const answerPng = `${spec.id}-1440-answer.png`;
    await page.evaluate(() => {
      for (const f of document.querySelectorAll("form")) {
        const dock = f.closest('[class*="sticky"], [class*="fixed"]') ?? f.parentElement ?? f;
        dock.dataset.evalHidden = dock.style.display;
        dock.style.display = "none";
      }
    });
    await response.screenshot({ path: fileURLToPath(new URL(answerPng, output)) });
    await page.evaluate(() => {
      for (const el of document.querySelectorAll("[data-eval-hidden]")) {
        el.style.display = el.dataset.evalHidden ?? "";
        delete el.dataset.evalHidden;
      }
    });
    result.screenshots.push(answerPng);
    result.judge = await judgeScreenshot(spec, answer, fileURLToPath(new URL(answerPng, output)), history);
    if (result.kind === "figure") {
      const bound = JSON.stringify(result.visualization.activities.map((item) => item.content));
      for (const cell of (spec.sources ?? []).flatMap((source) => Object.keys(source.cells ?? {}))) {
        check(bound.includes(`"${cell}"`), `figure misses cell ${cell}`);
      }
      const drawn = response.locator("figure[data-figure]").first();
      await expect(drawn).toBeVisible();
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 900 });
        await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
        const layout = await drawn.evaluate((node) => ({
          width: node.clientWidth, scrollWidth: node.scrollWidth, text: node.textContent ?? node.innerText,
          marks: node.querySelectorAll("ul[aria-label] > li, tbody tr, svg path, svg rect").length,
        }));
        result.layouts.push({ viewport: width, ...layout });
        content += ` ${layout.text}`;
        check(layout.scrollWidth <= layout.width + 2, `overflow at ${width}px`);
        for (const colorScheme of ["light", "dark"]) {
          await page.emulateMedia({ colorScheme });
          const png = `${spec.id}-${width}-${colorScheme}-figure.png`;
          await drawn.screenshot({ path: fileURLToPath(new URL(png, output)) });
          if (colorScheme === "light") result.screenshots.push(png);
        }
        await page.emulateMedia({ colorScheme: "light" });
      }
      await page.setViewportSize({ width: 1440, height: 900 });
    } else if (answer?.visualization_id) {
      await response.scrollIntoViewIfNeeded();
      await expect(response.locator("iframe").first()).toBeVisible();
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 900 });
        const frames = response.locator("iframe");
        for (let index = 0; index < await frames.count(); index++) {
          const frame = frames.nth(index).contentFrame();
          await expect(frame.locator("body")).not.toBeEmpty({ timeout: 30_000 });
          const png = `${spec.id}-${width}-${index}.png`;
          await frames.nth(index).screenshot({ path: fileURLToPath(new URL(png, output)) });
          result.screenshots.push(png);
        }
      }
      await page.setViewportSize({ width: 1440, height: 900 });
    }
    for (const term of spec.terms ?? spec.key_facts ?? []) check(normalized(content).includes(normalized(term)), `missing evidence: ${term}`);
    check(!/\u2014|\p{Extended_Pictographic}/u.test(content), "unwanted punctuation or symbols");
    result.heap = await cdp.send("Runtime.getHeapUsage");
    result.retained_frames = await page.locator("iframe").count();
    await writeFile(new URL(`${spec.id}.json`, output), JSON.stringify(result, null, 2));
    console.log(JSON.stringify({ id: spec.id, form: result.form ?? result.kind ?? "prose", turns: result.turns, cost_usd: +result.cost_usd.toFixed(4), input_tokens: result.input_tokens, elapsed_ms: result.elapsed_ms, height_px: result.dom.answer_height_px, dup_sources: result.dom.repeated_sources, failures }));
    byCase.set(spec.id, { room, answer, history: [...history, { q: spec.question, a: answer?.content ?? "" }] });
    previous = answer;
  }
  const failedCases = report.cases.filter((c) => c.failures.length > 0);
  report.success = report.errors.length === 0 && failedCases.length === 0;
  if (!report.success) process.exitCode = 1;
} catch (error) {
  report.failure = error.stack;
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
  if (qa) for (const roomId of rooms) {
    try { await api(qa, "delete", `/chatrooms/${roomId}`); } catch (error) { report.errors.push(error.message); process.exitCode = 1; }
  }
  if (admin && userId) await api(admin, "patch", `/users/${userId}`, { is_active: false });
  if (auth) await auth.post(base + "/auth/logout");
  await auth?.dispose(); await admin?.dispose(); await qa?.dispose();
  await writeFile(new URL("result.json", output), JSON.stringify(report, null, 2));
  await writeFile(new URL("review.html", output), renderReviewPage(report));
  console.log(JSON.stringify({ success: report.success, cases: report.cases.length, failed: report.cases.filter((c) => c.failures.length > 0).length, cost_usd: +report.cost_usd.toFixed(4), judge_cost_usd: +report.judge_cost_usd.toFixed(4), errors: report.errors }));
}
