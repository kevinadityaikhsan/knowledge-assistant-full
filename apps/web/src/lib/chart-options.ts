import type { ECBasicOption } from "echarts/types/dist/shared";

import type { ChartPalette } from "@/lib/echarts-theme";
import type { ChartSeries, ChartSpec } from "@/lib/figures";

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function seriesColor(spec: ChartSpec, s: ChartSeries, idx: number, p: ChartPalette): string {
  if (s.reference) return p.mutedForeground;
  if (spec.palette_mode === "sequential") return p.series[0];
  if (spec.palette_mode === "emphasis") return s.emphasized ? p.series[0] : p.mutedForeground;
  return p.series[s.color_slot % p.series.length] ?? p.series[idx % p.series.length];
}

function tooltipConfig(spec: ChartSpec, p: ChartPalette) {
  return {
    trigger: "axis" as const,
    backgroundColor: p.popover,
    borderColor: p.border,
    borderWidth: 1,
    textStyle: { color: p.popoverForeground, fontSize: 12, fontFamily: p.fontFamily },
    formatter: (params: unknown) => {
      const at = ((Array.isArray(params) ? params[0] : params) as { dataIndex?: number } | undefined)?.dataIndex;
      if (typeof at !== "number") return "";
      const head = spec.form === "stacked_bar" ? (spec.series[at]?.name ?? "") : (spec.items[at]?.label ?? "");
      const rows = spec.form === "stacked_bar"
        ? spec.items.map((it, i) => `<div>${esc(it.label)}: <strong>${esc(spec.series[at]?.shown[i] ?? "")}</strong></div>`)
        : spec.series.map((s) => {
            const cell = s.cells[at] ? ` <span style="opacity:0.65">(${esc(s.cells[at]!)})</span>` : "";
            return `<div>${spec.series.length > 1 ? `${esc(s.name)}: ` : ""}<strong>${esc(s.shown[at] ?? "")}</strong>${cell}</div>`;
          });
      return `<div style="font-weight:600;margin-bottom:2px">${esc(head)}</div>${rows.join("")}`;
    },
  };
}

function barOption(spec: ChartSpec, p: ChartPalette, base: ECBasicOption): ECBasicOption {
  const hasFocus = spec.items.some((i) => i.emphasized);
  const ref = spec.reference_line;
  const markLine = ref ? {
    silent: true,
    symbol: ["none", "none"],
    lineStyle: { color: p.mutedForeground, type: "solid" as const, width: 1 },
    label: { show: true, position: "insideEndTop" as const, color: p.mutedForeground, fontSize: 11, formatter: `${ref.label}: ${ref.shown}` },
    data: [{ xAxis: ref.value }],
  } : undefined;
  return {
    ...base,
    grid: { top: ref ? 24 : 6, right: 56, bottom: 6, left: 6, containLabel: true },
    xAxis: { type: "value", min: 0, show: false },
    yAxis: { type: "category", inverse: true, data: spec.items.map((i) => i.label), axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: p.foreground, fontSize: 12 } },
    series: spec.series.map((s, idx) => {
      const seqOp = spec.palette_mode === "sequential" && spec.series.length > 1 ? +(0.38 + (0.62 * idx) / (spec.series.length - 1)).toFixed(2) : 1;
      return {
        name: s.name,
        type: "bar",
        barMaxWidth: spec.series.length > 1 ? 14 : 20,
        barGap: "20%",
        itemStyle: { borderRadius: [0, 3, 3, 0], color: seriesColor(spec, s, idx, p) },
        label: { show: true, position: "right", distance: 6, color: p.foreground, fontSize: 11, formatter: (pt: { dataIndex: number }) => s.shown[pt.dataIndex] ?? "" },
        data: spec.items.map((it, i) => ({ value: s.values[i], itemStyle: { opacity: hasFocus && !it.emphasized ? 0.32 : seqOp } })),
        markLine: idx === 0 ? markLine : undefined,
      };
    }),
  };
}

function dumbbellOption(spec: ChartSpec, p: ChartPalette, base: ECBasicOption): ECBasicOption {
  const [s0, s1] = spec.series;
  const fmt = (v: number) => (spec.unit === "%" ? `${v}%` : `${v}`);
  return {
    ...base,
    grid: { top: 8, right: 48, bottom: 24, left: 6, containLabel: true },
    xAxis: { type: "value", axisLabel: { color: p.mutedForeground, fontSize: 11, formatter: fmt }, splitLine: { lineStyle: { color: p.border, type: "solid", opacity: 0.5 } } },
    yAxis: { type: "category", inverse: true, data: spec.items.map((i) => i.label), axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: p.foreground, fontSize: 12 } },
    series: [
      { type: "bar", stack: "span", silent: true, barWidth: 2, itemStyle: { color: "transparent" }, data: spec.items.map((_, i) => Math.min(s0.values[i] ?? 0, s1.values[i] ?? 0)) },
      { type: "bar", stack: "span", silent: true, barWidth: 2, itemStyle: { color: p.mutedForeground }, data: spec.items.map((_, i) => Math.abs((s1.values[i] ?? 0) - (s0.values[i] ?? 0))) },
      { name: s0.name, type: "scatter", symbolSize: 8, itemStyle: { color: p.mutedForeground }, data: s0.values },
      { name: s1.name, type: "scatter", symbolSize: 9, itemStyle: { color: p.series[0] }, data: s1.values, label: { show: true, position: "right", distance: 6, color: p.foreground, fontSize: 11, formatter: (pt: { dataIndex: number }) => s1.shown[pt.dataIndex] ?? "" } },
    ],
  };
}

function stackedOption(spec: ChartSpec, p: ChartPalette, base: ECBasicOption): ECBasicOption {
  const fmt = (v: number) => (spec.unit === "%" ? `${v}%` : `${v}`);
  return {
    ...base,
    grid: { top: 8, right: 16, bottom: 24, left: 6, containLabel: true },
    xAxis: { type: "value", min: 0, max: spec.type === "percent" ? 100 : undefined, axisLabel: { color: p.mutedForeground, fontSize: 11, formatter: fmt }, splitLine: { lineStyle: { color: p.border, type: "solid", opacity: 0.5 } } },
    yAxis: { type: "category", inverse: true, data: spec.series.map((s) => s.name), axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: p.foreground, fontSize: 12 } },
    series: spec.items.map((it, i) => ({ name: it.label, type: "bar", stack: "whole", barMaxWidth: 22, itemStyle: { color: p.series[i % p.series.length] }, data: spec.series.map((s) => s.values[i]) })),
  };
}

function lineOption(spec: ChartSpec, p: ChartPalette, base: ECBasicOption, onlyIdx?: number): ECBasicOption {
  const list = onlyIdx !== undefined ? [spec.series[onlyIdx]] : spec.series;
  const panelAxis = onlyIdx !== undefined ? spec.series_y_axes?.[onlyIdx] : null;
  const [yMin, yMax] = panelAxis ? [panelAxis[0], panelAxis[1]] : onlyIdx !== undefined ? [undefined, undefined] : (spec.y_range ?? [undefined, undefined]);
  const yInterval = panelAxis ? panelAxis[2] : onlyIdx === undefined ? (spec.y_interval ?? undefined) : undefined;
  const fmt = (v: number) => `${+v.toFixed(2)}${spec.unit === "%" ? "%" : ""}`;
  return {
    ...base,
    grid: { top: 12, right: spec.end_labels && onlyIdx === undefined ? (spec.series.length > 1 ? 110 : 48) : 16, bottom: 22, left: 8, containLabel: true },
    xAxis: { type: "category", boundaryGap: false, data: spec.items.map((i) => i.label), axisLine: { lineStyle: { color: p.border } }, axisTick: { show: false }, axisLabel: { color: p.mutedForeground, fontSize: 11, hideOverlap: true } },
    yAxis: { type: "value", min: yMin, max: yMax, interval: yInterval, splitNumber: onlyIdx !== undefined ? 3 : 4, axisLabel: { color: p.mutedForeground, fontSize: 11, formatter: fmt }, splitLine: { lineStyle: { color: p.border, type: "solid", opacity: 0.5 } } },
    series: list.map((s, idx) => {
      const col = seriesColor(spec, s, onlyIdx ?? idx, p);
      const last = [...s.shown].reverse().find((v) => v && v !== "Missing") ?? "";
      return {
        name: s.name,
        type: "line",
        smooth: false,
        symbol: "circle",
        symbolSize: s.reference ? 4 : 5,
        data: s.values,
        itemStyle: { color: col },
        lineStyle: { color: col, width: s.emphasized ? 2.5 : s.reference ? 1.4 : 2, type: s.reference ? "dashed" : "solid" },
        endLabel: spec.end_labels && onlyIdx === undefined ? { show: true, distance: 6, color: p.foreground, fontSize: 11, formatter: spec.series.length > 1 ? `${s.name} ${last}` : last } : undefined,
      };
    }),
  };
}

/** Map a server-compiled render spec to an ECharts option without layout heuristics. */
export function buildChartOption(spec: ChartSpec, palette: ChartPalette, reduced: boolean, onlySeries?: number): ECBasicOption {
  const base: ECBasicOption = { animation: !reduced, animationDuration: 220, textStyle: { fontFamily: palette.fontFamily, color: palette.foreground }, tooltip: tooltipConfig(spec, palette) };
  if (spec.form === "dumbbell" && spec.series.length === 2) return dumbbellOption(spec, palette, base);
  if (spec.form === "stacked_bar") return stackedOption(spec, palette, base);
  if (spec.form === "line" || spec.form === "small_multiples") return lineOption(spec, palette, base, onlySeries);
  return barOption(spec, palette, base);
}
