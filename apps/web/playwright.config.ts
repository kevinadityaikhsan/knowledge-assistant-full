import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  use: { baseURL: "http://localhost:3100", viewport: { width: 1440, height: 1000 }, contextOptions: { reducedMotion: "reduce" } },
  webServer: [{ command: "node tests/native-runtime-api.mjs", url: "http://127.0.0.1:3180/health", timeout: 10_000 }, {
    command: [
      "npm run build",
      `node -e "require('node:fs').cpSync('.next/static', '.next/standalone/.next/static', { recursive: true })"`,
      `node -e "require('node:fs').cpSync('public', '.next/standalone/public', { recursive: true })"`,
      "node .next/standalone/server.js",
    ].join(" && "),
    env: { HOSTNAME: "127.0.0.1", PORT: "3100", API_ORIGIN: "http://127.0.0.1:3180" },
    url: "http://localhost:3100/login",
    timeout: 240_000,
  }],
});
