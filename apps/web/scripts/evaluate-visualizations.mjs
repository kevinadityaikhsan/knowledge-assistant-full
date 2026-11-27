import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium, expect, request } from "@playwright/test";

if (!process.argv.includes("--live")) throw new Error("Pass --live to run billable visualization checks.");
const root = new URL("../../../", import.meta.url);
process.loadEnvFile(fileURLToPath(new URL(".env", root)));
const manifest = JSON.parse(await readFile(new URL("evaluation/corpus.json", root), "utf8"));
const all = JSON.parse(await readFile(new URL("evaluation/visualization_cases.json", root), "utf8"));
const chosen = process.argv.filter((arg) => arg.startsWith("--case=")).map((arg) => arg.slice(7));
const cases = chosen.length ? all.filter((spec) => chosen.includes(spec.id)) : all;
assert(cases.length, "No visualization case matches --case.");
const output = new URL(".work/visualization-evaluation/", root);
await mkdir(output, { recursive: true });
const base = "http://localhost:3000/api/v1";
const report = { cases: [], errors: [], cost_usd: 0 };
const rooms = [];
let auth, admin, qa, browser, userId;
let spaceIds;

async function api(client, method, path, data) {
  const response = await client[method](base + path, { data, timeout: 240_000 });
  assert(response.ok(), `${method} ${path}: ${response.status()}`);
  return response.status() === 204 ? null : response.json();
}

const normalized = (text) => text.toLowerCase().replace(/[.,\s]/g, "");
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
    await api(admin, "patch", `/users/${userId}`, { is_active: true });
    temporary = await api(admin, "post", `/users/${userId}/reset-password`, {});
  } else {
    temporary = await api(admin, "post", "/users", { email, name, group_id: "default" });
    user = temporary.user;
    userId = user.id;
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
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, reducedMotion: "reduce", colorScheme: "light" });
  await api(context.request, "post", "/auth/login", { email, password });
  const page = await context.newPage();
  page.on("pageerror", (error) => report.errors.push(error.message));
  const cdp = await context.newCDPSession(page);
  let room, previous;
  for (const spec of cases) {
    if (!room || spec.fresh) {
      room = await api(qa, "post", "/chatrooms", { title: spec.id, space_ids: [spaceIds[spec.space]] });
      rooms.push(room.id);
      previous = null;
      await page.goto(`http://localhost:3000/chat/${room.id}`);
    }
    const target = previous;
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
    const result = { id: spec.id, room_id: room.id, message: answer, elapsed_ms: Date.now() - started, first_visual_ms: await Promise.race([firstVisual, Promise.resolve(null)]), layouts: [] };
    report.cases.push(result);
    report.cost_usd += answer?.usage?.cost_usd ?? 0;
    assert(answer && answer.status === "completed", `${spec.id}: answer did not complete.`);
    // A null expectation records the presentation an answer chose without judging it.
    if (spec.visual !== null) assert.equal(!!answer.visualization_id, spec.visual, `${spec.id}: unexpected presentation.`);
    if (spec.adjust) assert.equal(answer.visualization_parent_id, spec.parent ? target.id : null, `${spec.id}: incorrect edit lineage.`);
    for (const source of spec.sources ?? []) assert(answer.citations.some((citation) => citation.filename === source.document && citation.page_start <= source.page && citation.page_end >= source.page), `${spec.id}: missing source ${source.document}:${source.page}`);
    const response = page.locator(`#message-${answer.id}`);
    let content = answer.content;
    if (answer.visualization_id) {
      result.visualization = await api(qa, "get", `/messages/${answer.id}/visualization`);
      result.kind = result.visualization.activities.some((item) => item.activityType === "knowledge-figure") ? "figure" : "sandbox";
      if (spec.renderer) assert.equal(result.kind, spec.renderer, `${spec.id}: unexpected renderer.`);
    }
    if (result.kind === "figure") {
      // The figure's saved cells, which every point and bar is bound to, hold each oracle cell.
      const bound = JSON.stringify(result.visualization.activities.map((item) => item.content));
      for (const cell of (spec.sources ?? []).flatMap((source) => Object.keys(source.cells ?? {}))) {
        assert(bound.includes(`"${cell}"`), `${spec.id}: figure misses cell ${cell}.`);
      }
      const drawn = response.locator("figure[data-figure]").first();
      await expect(drawn).toBeVisible();
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 2000 });
        const layout = await drawn.evaluate((node) => ({
          width: node.clientWidth, scrollWidth: node.scrollWidth, text: node.textContent ?? node.innerText,
          marks: node.querySelectorAll("ul[aria-label] > li, tbody tr, svg path, svg rect").length,
        }));
        result.layouts.push({ viewport: width, ...layout });
        content += ` ${layout.text}`;
        assert(layout.scrollWidth <= layout.width + 2, `${spec.id}: unreadable figure at ${width}px.`);
        if (spec.chart) assert(layout.marks > 0, `${spec.id}: figure bars missing.`);
        for (const colorScheme of ["light", "dark"]) {
          await page.emulateMedia({ colorScheme });
          await drawn.screenshot({ path: fileURLToPath(new URL(`${spec.id}-${width}-${colorScheme}-figure.png`, output)) });
        }
        await page.emulateMedia({ colorScheme: "light" });
      }
      await page.setViewportSize({ width: 1440, height: 1000 });
    } else if (answer.visualization_id) {
      await response.scrollIntoViewIfNeeded();
      await expect(response.locator("iframe").first()).toBeVisible();
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 2000 });
        const frames = response.locator("iframe");
        for (let index = 0; index < await frames.count(); index++) {
          const frame = frames.nth(index).contentFrame();
          await expect(frame.locator("body")).not.toBeEmpty({ timeout: 30_000 });
          const layout = await frame.locator("body").evaluate((body) => {
            const charts = [...body.querySelectorAll("canvas")].map((canvas) => window.Chart?.getChart(canvas)).filter(Boolean);
            const labels = [...body.querySelectorAll("svg text")].filter((node) => node.getBoundingClientRect().width);
            return {
              width: body.clientWidth, scrollWidth: body.scrollWidth, height: body.scrollHeight,
              text: body.innerText, chartData: charts.map((chart) => chart.data),
              marks: body.querySelectorAll("canvas,svg,[role='img'],[role='graphics-document'],figure[aria-label]").length,
              smallLabels: labels.filter((node) => parseFloat(getComputedStyle(node).fontSize) * Math.abs(node.getScreenCTM()?.a ?? 1) < 10).length,
              innerScroll: [...body.querySelectorAll("*")].filter((node) => /(auto|scroll)/.test(getComputedStyle(node).overflowY) && node.scrollHeight > node.clientHeight + 2).length,
            };
          });
          result.layouts.push({ viewport: width, ...layout });
          content += ` ${layout.text} ${JSON.stringify(layout.chartData)}`;
          assert(layout.scrollWidth <= layout.width + 2 && layout.innerScroll === 0 && layout.smallLabels === 0, `${spec.id}: unreadable layout at ${width}px.`);
          if (spec.chart) assert(layout.marks > 0, `${spec.id}: chart marks missing.`);
          await frames.nth(index).screenshot({ path: fileURLToPath(new URL(`${spec.id}-${width}-${index}.png`, output)) });
        }
      }
      await page.setViewportSize({ width: 1440, height: 1000 });
      await expect(response.getByRole("alert")).toHaveCount(0);

    }
    for (const term of spec.terms) assert(normalized(content).includes(normalized(term)), `${spec.id}: expected evidence missing: ${term}`);
    assert(!/\u2014|\p{Extended_Pictographic}/u.test(content), `${spec.id}: unwanted punctuation or symbols.`);
    result.heap = await cdp.send("Runtime.getHeapUsage");
    result.retained_frames = await page.locator("iframe").count();
    await writeFile(new URL(`${spec.id}.json`, output), JSON.stringify(result, null, 2));
    console.log(JSON.stringify({ id: spec.id, kind: result.kind ?? "prose", cost_usd: answer.usage.cost_usd, output_tokens: answer.usage.output_tokens, elapsed_ms: result.elapsed_ms, first_visual_ms: result.first_visual_ms }));
    previous = answer;
  }
  assert.equal(report.errors.length, 0, report.errors.join("\n"));
  report.success = true;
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
  console.log(JSON.stringify({ success: report.success, failure: report.failure, cases: report.cases.length, cost_usd: report.cost_usd }));
}
