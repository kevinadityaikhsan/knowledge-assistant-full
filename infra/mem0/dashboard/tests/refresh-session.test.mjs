import assert from "node:assert/strict";
import test from "node:test";
import { forgetSession, readRefreshToken, rotateSession } from "../src/lib/refresh-session.ts";

test("refresh cookies reject malformed or empty token bodies", async () => {
  for (const body of ["{", "null", "[]", '{"refresh_token":3}', '{"refresh_token":"  "}']) {
    assert.equal(await readRefreshToken(new Request("http://mem0", { method: "PUT", body })), null);
  }
  const body = JSON.stringify({ refresh_token: "valid" });
  assert.equal(await readRefreshToken(new Request("http://mem0", { method: "PUT", body })), "valid");
});

test("concurrent refreshes and the resulting cookie share one valid rotation", async () => {
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    await new Promise(resolve => setTimeout(resolve, 5));
    return Response.json({ access_token: "access-a", refresh_token: "next-a" });
  };
  const results = await Promise.all(Array.from({ length: 8 }, () => rotateSession("old-a", "http://mem0")));
  assert.equal(calls, 1);
  assert.ok(results.every(value => value.refresh_token === "next-a"));
  assert.equal((await rotateSession("next-a", "http://mem0")).access_token, "access-a");
  assert.equal(calls, 1);
});

test("in-flight refresh remains coalesced while a backend is slow", async () => {
  const original = Date.now;
  let clock = 1000;
  Date.now = () => clock;
  let calls = 0;
  let finish;
  globalThis.fetch = () => { calls++; return new Promise(resolve => { finish = resolve; }); };
  try {
    const first = rotateSession("slow", "http://mem0");
    clock += 6000;
    const second = rotateSession("slow", "http://mem0");
    finish(Response.json({ access_token: "access-slow", refresh_token: "next-slow" }));
    await Promise.all([first, second]);
    assert.equal(calls, 1);
  } finally { Date.now = original; }
});

test("failed or malformed rotations can be retried", async () => {
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return calls === 1 ? Response.json({ invalid: true })
      : Response.json({ access_token: "access-b", refresh_token: "next-b" });
  };
  assert.equal((await rotateSession("retry", "http://mem0")).status, 502);
  assert.equal((await rotateSession("retry", "http://mem0")).status, 200);
  assert.equal(calls, 2);
});

test("a logged-out token cannot reuse its cached rotation", async () => {
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return Response.json({ access_token: `access-${calls}`, refresh_token: `next-${calls}` });
  };
  await rotateSession("logout-a", "http://mem0");
  forgetSession("next-1");
  assert.equal((await rotateSession("next-1", "http://mem0")).access_token, "access-2");
  assert.equal(calls, 2);
});

test("eviction keeps rotations that are still in flight", async () => {
  const pending = [];
  globalThis.fetch = () => new Promise(resolve => { pending.push(resolve); });
  const first = rotateSession("flight-0", "http://mem0");
  for (let index = 1; index < 140; index++) void rotateSession(`flight-${index}`, "http://mem0");
  const again = rotateSession("flight-0", "http://mem0");
  for (const resolve of pending) resolve(Response.json({ access_token: "a", refresh_token: `n${pending.indexOf(resolve)}` }));
  await Promise.all([first, again]);
  assert.equal(pending.length, 140);
});
