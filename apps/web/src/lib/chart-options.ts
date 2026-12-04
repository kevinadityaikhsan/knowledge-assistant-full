import type { ECBasicOption } from "echarts/types/dist/shared";

import type { ChartPalette } from "@/lib/echarts-theme";
import type { Spec, SpecSeries } from "@/lib/figures";

const escape = (text: string) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/** The mark color a spec role names: the accent, the neutral, a series slot or a period shade. */
export function roleColor(role: string | undefined, palette: ChartPalette): { color: string; opacity: number } {
  if (role === "muted") return { color: palette.mutedForeground, opacity: 0.35 };
  if (role?.startsWith("series-")) return { color: palette.series[(Number(role.slice(7)) - 1) % palette.series.length], opacity: 1 };
  if (role?.startsWith("shade-")) return { color: palette.series[0], opacity: 0.35 + 0.65 * Number(role.slice(6)) / 100 };
  return { color: palette.series[0], opacity: 1 };
}

function tooltip(palette: ChartPalette, rows: (index: number) => string[], title: (index: number) => string) {
  return {
    trigger: "axis" as const,
    axisPointer: { type: "shadow" as const, shadowStyle: { color: palette.muted, opacity: 0.4 } },
    backgroundColor: palette.popover,
    borderColor: palette.border,
    textStyle: { color: palette.popoverForeground, fontSize: 12, fontFamily: palette.fontFamily },
    formatter: (params: unknown) => {
      const first = (Array.isArray(params) ? params[0] : params) as { dataIndex?: number };
      const at = first?.dataIndex ?? 0;
      return `<div style="font-weight:600">${escape(title(at))}</div>${rows(at).map((row) => `<div>${escape(row)}</div>`).join("")}`;
    },
  };
}

const cell = (series: SpecSeries, at: number) => series.cells?.[at] ? `, cell ${series.cells[at]}` : "";

/** Every item label shows on up to the two lines a row has room for, while the tooltip holds its full text. */
function itemLabels(palette: ChartPalette, chart: number) {
  const width = Math.round(Math.min(260, chart * (chart < 480 ? 0.45 : 0.33)));
  // An average letter of 12px text takes 6px, and wrapping leaves part of each line empty.
  const room = Math.floor((2 * width) / 6.8);
  return {
    color: palette.foreground, fontSize: 12, lineHeight: 14, interval: 0, width, height: 28,
    overflow: "break" as const, lineOverflow: "truncate" as const,
    formatter: (name: string) => name.length > room ? `${name.slice(0, room - 1).trimEnd()}…` : name,
  };
}

function bars(spec: Spec, palette: ChartPalette, grouped: boolean, width: number): ECBasicOption {
  const reference = !grouped && spec.series.length === 1 ? spec.references[0] : undefined;
  return {
    grid: { left: 4, right: 52, top: reference ? 22 : 4, bottom: 4, outerBoundsMode: "same", outerBoundsContain: "axisLabel" },
    xAxis: { type: "value", min: 0, show: false },
    yAxis: {
      type: "category", inverse: true, data: spec.axis, axisLine: { show: false }, axisTick: { show: false },
      axisLabel: itemLabels(palette, width),
    },
    tooltip: tooltip(palette, (at) => spec.series.map((s) => `${spec.series.length > 1 ? `${s.name}: ` : ""}${s.shown[at] ?? "Missing"}${cell(s, at)}`), (at) => spec.axis[at]),
    series: spec.series.map((s, index) => ({
      type: "bar",
      name: s.name,
      barMaxWidth: grouped ? 12 : 20,
      barGap: "15%",
      itemStyle: { borderRadius: [0, 4, 4, 0] },
      label: { show: true, position: "right", color: palette.foreground, fontSize: 12, formatter: (p: { dataIndex: number }) => s.shown[p.dataIndex] ?? "" },
      data: s.values.map((value, at) => {
        const role = grouped ? spec.roles?.[index] : spec.roles?.[at];
        const { color, opacity } = roleColor(role, palette);
        const muted = grouped && spec.item_roles?.[at] === "muted" ? 0.35 : 1;
        return { value, itemStyle: { color, opacity: opacity * muted } };
      }),
      markLine: reference && index === 0 ? {
        silent: true, symbol: "none", lineStyle: { color: palette.mutedForeground, type: "dashed", width: 1 },
        label: { position: "end", color: palette.mutedForeground, fontSize: 11, formatter: `${reference.name} ${reference.shown[0] ?? ""}` },
        data: [{ xAxis: reference.values[0] }],
      } : undefined,
    })),
  };
}

function dumbbell(spec: Spec, palette: ChartPalette, width: number): ECBasicOption {
  const [before, after] = spec.series;
  const low = spec.axis.map((_, at) => Math.min(before.values[at] ?? 0, after.values[at] ?? 0));
  const span = spec.axis.map((_, at) => Math.abs((after.values[at] ?? 0) - (before.values[at] ?? 0)));
  const dots = [before, after].map((s, index) => ({
    type: "scatter", name: s.name, symbolSize: 10, z: 3,
    itemStyle: { ...roleColor(spec.roles?.[index], palette), borderColor: palette.card, borderWidth: 2 },
    label: index === 1 ? { show: true, position: "right", color: palette.foreground, fontSize: 12, formatter: (p: { dataIndex: number }) => s.shown[p.dataIndex] ?? "" } : undefined,
    data: s.values,
  }));
  return {
    grid: { left: 4, right: 52, top: 4, bottom: 4, outerBoundsMode: "same", outerBoundsContain: "axisLabel" },
    xAxis: { type: "value", show: false, scale: true },
    yAxis: { type: "category", inverse: true, data: spec.axis, axisLine: { show: false }, axisTick: { show: false }, axisLabel: itemLabels(palette, width) },
    tooltip: tooltip(palette, (at) => [before, after].map((s) => `${s.name}: ${s.shown[at] ?? "Missing"}${cell(s, at)}`), (at) => spec.axis[at]),
    series: [
      { type: "bar", stack: "span", silent: true, itemStyle: { color: "transparent" }, data: low, barWidth: 2 },
      { type: "bar", stack: "span", silent: true, itemStyle: { color: palette.border }, data: span, barWidth: 2 },
      ...dots,
    ],
  };
}

function stacked(spec: Spec, palette: ChartPalette, width: number): ECBasicOption {
  // A segment shows its value inside only where the text fits with room on both sides.
  const plot = (width - 60) / Math.max(1, ...spec.series.map((s) => s.values.reduce<number>((sum, v) => sum + (v ?? 0), 0)));
  return {
    grid: { left: 4, right: 8, top: 4, bottom: 4, outerBoundsMode: "same", outerBoundsContain: "axisLabel" },
    xAxis: { type: "value", show: false, max: (extent: { max: number }) => extent.max },
    yAxis: { type: "category", inverse: true, data: spec.series.map((s) => s.name), axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: palette.foreground, fontSize: 12 } },
    tooltip: tooltip(palette, (at) => spec.axis.map((part, index) => `${part}: ${spec.series[at].shown[index] ?? "Missing"}`), (at) => spec.series[at].name),
    series: spec.axis.map((part, index) => ({
      type: "bar", name: part, stack: "whole", barMaxWidth: 20,
      itemStyle: { ...roleColor(spec.roles?.[index], palette), borderColor: palette.card, borderWidth: 1 },
      label: { show: true, position: "inside", fontSize: 11, formatter: (p: { dataIndex: number }) => {
        const text = spec.series[p.dataIndex].shown[index] ?? "";
        return (spec.series[p.dataIndex].values[index] ?? 0) * plot >= text.length * 7 + 12 ? text : "";
      } },
      data: spec.series.map((s) => s.values[index]),
    })),
  };
}

function lines(spec: Spec, palette: ChartPalette, width: number): ECBasicOption {
  const room = spec.end_labels === "name" ? Math.round(Math.min(160, width * 0.32)) : spec.end_labels ? 44 : 16;
  const panels = spec.multiples ? spec.series.map((_, at) => at) : [0];
  const height = 100 / panels.length;
  const drawn = (s: SpecSeries, index: number, reference: boolean, panel: number) => ({
    type: "line", name: s.name, xAxisIndex: panel, yAxisIndex: panel, data: s.values, connectNulls: false,
    symbol: "circle", symbolSize: reference ? 0 : 8, z: reference ? 1 : 2,
    lineStyle: { width: reference ? 1 : 2, type: reference ? "dashed" : "solid", color: reference ? palette.mutedForeground : roleColor(spec.roles?.[index], palette).color, opacity: reference ? 1 : roleColor(spec.roles?.[index], palette).opacity },
    itemStyle: { color: reference ? palette.mutedForeground : roleColor(spec.roles?.[index], palette).color, borderColor: palette.card, borderWidth: 2 },
    endLabel: spec.end_labels && !reference ? { show: true, color: palette.foreground, fontSize: 12, width: room - 8, overflow: "break",
      formatter: () => [spec.end_labels === "name" ? s.name : "", [...s.shown].reverse().find((t) => t) ?? ""].filter(Boolean).join(" ") } : undefined,
  });
  return {
    grid: panels.map((panel) => ({ left: 4, right: room, top: `${panel * height + 4}%`, height: `${height - 10}%`, outerBoundsMode: "same", outerBoundsContain: "axisLabel" })),
    xAxis: panels.map((panel) => ({
      type: "category", gridIndex: panel, data: spec.axis, boundaryGap: false,
      axisLine: { lineStyle: { color: palette.border } }, axisTick: { show: false },
      axisLabel: { show: panel === panels.length - 1, color: palette.mutedForeground, fontSize: 11, hideOverlap: true },
    })),
    yAxis: panels.map((panel) => ({
      type: "value", gridIndex: panel,
      ...(spec.multiples ? { ...spec.panel_ranges?.[panel], interval: spec.panel_ranges?.[panel].step } : { ...spec.axis_range, interval: spec.axis_range?.step }),
      axisLabel: { color: palette.mutedForeground, fontSize: 11 },
      splitLine: { lineStyle: { color: palette.border, width: 1, type: "solid" } },
    })),
    tooltip: { ...tooltip(palette, (at) => [...spec.series, ...spec.references].map((s) => `${s.name}: ${s.shown[at] ?? "Missing"}${cell(s, at)}`), (at) => spec.axis[at]), axisPointer: { type: "line", lineStyle: { color: palette.border } } },
    series: [
      ...spec.series.map((s, index) => drawn(s, index, false, spec.multiples ? index : 0)),
      ...(spec.multiples ? [] : spec.references.map((s, index) => drawn(s, index, true, 0))),
    ],
  };
}

/** The ECharts options that draw a spec's form, or null for forms drawn as HTML. */
export function chartOptions(spec: Spec, palette: ChartPalette, reduced: boolean, width: number): ECBasicOption | null {
  const base = { animation: !reduced, animationDuration: 240, textStyle: { fontFamily: palette.fontFamily, color: palette.foreground } };
  const form = spec.form === "bar" || spec.form === "grouped" ? bars(spec, palette, spec.form === "grouped", width)
    : spec.form === "dumbbell" ? dumbbell(spec, palette, width)
    : spec.form === "stacked" ? stacked(spec, palette, width)
    : spec.form === "line" ? lines(spec, palette, width)
    : null;
  return form && { ...base, ...form };
}

/** The legend's entries: a swatch per series or stacked part, and a dashed key per reference line. */
export function legendItems(spec: Spec, palette: ChartPalette): { name: string; color: string; opacity: number; line: "solid" | "dashed" | null }[] {
  if (!spec.legend) return [];
  const names = spec.form === "stacked" ? spec.axis : spec.series.map((s) => s.name);
  const line = spec.form === "line" ? "solid" as const : null;
  const references = line ? spec.references.map((s) => ({ name: s.name, color: palette.mutedForeground, opacity: 1, line: "dashed" as const })) : [];
  return [...names.map((name, at) => ({ name, ...roleColor(spec.roles?.[at], palette), line })), ...references];
}
