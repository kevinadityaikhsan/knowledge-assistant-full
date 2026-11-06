import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  use: { baseURL: "http://localhost:3100", viewport: { width: 1440, height: 1000 }, contextOptions: { reducedMotion: "reduce" } },
  webServer: {
    command: "npm run dev -- --hostname 127.0.0.1 --port 3100",
    url: "http://localhost:3100/login",
    timeout: 120_000,
  },
});
