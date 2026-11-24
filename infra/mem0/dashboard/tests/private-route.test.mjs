import assert from "node:assert/strict";
import test from "node:test";
import { isPrivate } from "../src/lib/private-route.ts";

test("operational routes stay private however their path is encoded", () => {
  for (const path of ["/metrics", "/%6d%65%74%72%69%63%73", "/%6fpenapi.json", "/health/%72eady", "/internal/%6demories", "/docs/", "/%E0%A4%A", "/memories/../metrics", "/./metrics", "/%2e%2e/internal/x", "/a%3f/../../metrics", "//metrics", "/%5cmetrics", "/health%2f%2fready"]) {
    assert.equal(isPrivate(path), true, path);
  }
  for (const path of ["/memories", "/%6demories", "/health", "/entities/user/abc"]) {
    assert.equal(isPrivate(path), false, path);
  }
});
