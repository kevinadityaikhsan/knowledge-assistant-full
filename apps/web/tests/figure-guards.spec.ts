import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const FILES = ["echarts-canvas.tsx", "visual-card.tsx", "matrix-figure.tsx", "frame-controls.tsx"].map((name) => readFileSync(join(__dirname, "..", "src", "features", "chat", name), "utf8"));
const TOOLS = /BuildVisual|generateSandboxedUi|RunSql|DescribeTable/;

test("visual code draws with theme tokens only", () => {
  for (const source of FILES) {
    expect(source).not.toMatch(/#[0-9a-f]{3,8}\b|\b(?:rgb|rgba|hsl|oklch)\(/i);
    expect(source).not.toMatch(/\b(?:bg|text|border|fill|stroke)-(?:slate|gray|zinc|red|orange|amber|yellow|green|emerald|teal|sky|blue|indigo|violet|purple|pink|rose)-\d/);
  }
});

test("visual text names no internal tool", () => {
  for (const source of FILES) expect(source).not.toMatch(TOOLS);
});
