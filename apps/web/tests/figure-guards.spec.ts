import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { chartOptions } from "../src/lib/chart-options";
import type { ChartPalette } from "../src/lib/echarts-theme";
import type { Spec } from "../src/lib/figures";

const FILES = ["features/chat/echarts-canvas.tsx", "features/chat/visual-card.tsx", "features/chat/matrix-figure.tsx", "features/chat/frame-controls.tsx", "lib/chart-options.ts"].map((name) => readFileSync(join(__dirname, "..", "src", name), "utf8"));
const TOOLS = /\bVisualize\b|CompareClauses|generateSandboxedUi|RunSql|DescribeTable/;

test("visual code draws with theme tokens only", () => {
  for (const source of FILES) {
    expect(source).not.toMatch(/#[0-9a-f]{3,8}\b|\b(?:rgb|rgba|hsl|oklch)\(/i);
    expect(source).not.toMatch(/\b(?:bg|text|border|fill|stroke)-(?:slate|gray|zinc|red|orange|amber|yellow|green|emerald|teal|sky|blue|indigo|violet|purple|pink|rose)-\d/);
  }
});

test("visual text names no internal tool", () => {
  for (const source of FILES) expect(source).not.toMatch(TOOLS);
});

test("an item label stays within the two lines its row has room for", () => {
  const long = "Information and communication; financial and insurance activities; real estate activities";
  const spec = { form: "bar", axis: [long, "Education"], series: [{ name: "Injuries", values: [2, 1], shown: ["2", "1"] }], references: [] } as unknown as Spec;
  const drawn = chartOptions(spec, { series: ["accent"] } as unknown as ChartPalette, true, 720) as { yAxis: { axisLabel: { formatter: (name: string) => string; width: number; height: number } } };
  const label = drawn.yAxis.axisLabel;
  expect(label.formatter("Education")).toBe("Education");
  expect(label.formatter(long)).toMatch(/^Information and communication.*…$/);
  expect(label.formatter(long).length * 6).toBeLessThan(2 * label.width);
  expect(label.height).toBe(28);
});
