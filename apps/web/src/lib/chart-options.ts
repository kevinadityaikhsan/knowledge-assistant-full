import type { ECBasicOption } from "echarts/types/dist/shared";
import type { ChartPalette } from "@/lib/echarts-theme";
import type { DataView, Point, Series } from "@/lib/figures";

const colorIndex = (name: string) => [...name].reduce((code, character) => (code * 31 + character.charCodeAt(0)) >>> 0, 0);
const label = (point: Point | undefined) => point?.shown || "";
const value = (point: Point | undefined) => typeof point?.value === "number" ? point.value : null;

function trackColor(series: Series, index: number, view: DataView, palette: ChartPalette) {
  if (series.emphasis || view.series.length === 1) return palette.series[0];
  if (view.series.some((line) => line.emphasis)) return palette.mutedForeground;
  if (view.series.every((line) => line.period)) return palette.series[0];
  return palette.series[(colorIndex(series.name) || index) % palette.series.length];
}

function dumbbell(view: DataView, palette: ChartPalette, emphasis: boolean) {
  return [{
    type: "custom",
    name: view.title,
    renderItem: (_: unknown, api: { value: (n: number) => number; coord: (point: number[]) => number[] }) => {
      const at = api.value(0);
      const [before, after] = view.series.map((series) => series.points[at]);
      if (value(before) === null || value(after) === null) return;
      const [x1, y1] = api.coord([api.value(1), at]);
      const [x2, y2] = api.coord([api.value(2), at]);
      const color = before.emphasis || after.emphasis || !emphasis ? palette.series[0] : palette.mutedForeground;
      return { type: "group", children: [
        { type: "line", shape: { x1, y1, x2, y2 }, style: { stroke: palette.mutedForeground, lineWidth: 1 } },
        { type: "circle", shape: { cx: x1, cy: y1, r: 4 }, style: { fill: palette.card, stroke: color, lineWidth: 2 } },
        { type: "circle", shape: { cx: x2, cy: y2, r: 4 }, style: { fill: color } },
        { type: "text", style: { x: x1, y: y1 - 11, text: label(before), fill: palette.foreground, align: "center", fontSize: 10 } },
        { type: "text", style: { x: x2, y: y2 + 11, text: label(after), fill: palette.foreground, align: "center", fontSize: 10 } },
      ] };
    },
    encode: { x: [1, 2], y: 0 },
    data: view.items.map((_, at) => [at, ...view.series.map((series) => value(series.points[at]))]),
  }];
}

export function chartOptions(view: DataView, palette: ChartPalette, reduced: boolean): ECBasicOption {
  const line = view.form === "line" || view.form === "small-multiples";
  const grouped = view.form === "grouped-bar" || view.form === "stacked-bar";
  const emphasis = view.series.some((track) => track.emphasis || track.points.some((point) => point.emphasis));
  const reference = view.reference?.value;
  const unit = view.unit === "percent" ? "%" : "";
  const textStyle = { color: palette.foreground, fontFamily: palette.fontFamily, fontSize: 11 };
  const grid = { left: 8, right: line ? 92 : 52, top: grouped || (line && view.series.length > 1) ? 28 : 12, bottom: 10, containLabel: true };
  const category = {
    type: "category", data: view.items, inverse: !line, axisTick: { show: false },
    axisLine: { show: false },
    axisLabel: {
      color: palette.foreground, width: line ? 62 : 114, overflow: line ? "truncate" : "break",
      lineHeight: 12, height: line ? undefined : 24, lineOverflow: "truncate", hideOverlap: true,
    },
  };
  const numeric = {
    type: "value", min: line ? view.axis?.min : (min: { min: number }) => Math.min(min.min, 0),
    max: line ? view.axis?.max : reference == null ? undefined : (range: { max: number }) => Math.max(range.max, reference),
    show: line, splitNumber: 3,
    axisLabel: { color: palette.mutedForeground, formatter: (n: number) => `${Number(n.toPrecision(4))}${unit}` },
    splitLine: { lineStyle: { color: palette.border, width: 1, type: "solid" } },
  };
  const series = view.form === "dumbbell" ? dumbbell(view, palette, emphasis) : view.series.map((track, index) => {
    const color = trackColor(track, index, view, palette);
    return {
      type: line ? "line" : "bar", name: track.name, color, showSymbol: false,
      barMaxWidth: grouped ? 15 : 18,
      stack: view.form === "stacked-bar" ? "share" : undefined,
      lineStyle: track.emphasis ? { width: 3 } : { width: 2 },
      labelLayout: { hideOverlap: true, moveOverlap: "shiftY" },
      label: {
        show: !line && view.form !== "stacked-bar",
        color: palette.foreground, fontSize: 11, position: "right",
        formatter: ({ dataIndex }: { dataIndex: number }) => label(track.points[dataIndex]),
      },
      endLabel: line && view.series.length <= 4 ? {
        show: true, color: palette.foreground, width: 86, overflow: "truncate", fontSize: 10,
        formatter: ({ dataIndex }: { dataIndex: number }) => `${track.name} ${label(track.points[dataIndex])}`,
      } : undefined,
      markLine: !line && index === 0 && view.reference?.value !== null && view.reference?.value !== undefined ? {
        symbol: "none", label: { show: false }, lineStyle: { color: palette.mutedForeground, type: "dashed" },
        data: [{ name: view.reference.name, xAxis: view.reference.value }],
      } : undefined,
      data: track.points.map((point, at) => ({
        name: view.items[at], value: value(point),
        label: !line && typeof point.value === "number" && point.value < 0 ? { position: "left" } : undefined,
        itemStyle: { color: !line && emphasis && !track.emphasis && !point.emphasis ? palette.mutedForeground : color,
          opacity: track.period && grouped ? 0.5 + 0.5 * (index + 1) / view.series.length : 1 },
      })),
    };
  });
  return {
    animation: !reduced, animationDuration: 170, textStyle, grid, series,
    xAxis: line ? category : numeric, yAxis: line ? numeric : category,
    legend: grouped || (line && view.series.length > 1) ? { top: 0, textStyle, type: "scroll", itemHeight: 8 } : undefined,
    tooltip: {
      trigger: "axis", confine: true, renderMode: "richText", backgroundColor: palette.popover,
      borderColor: palette.border, textStyle: { color: palette.popoverForeground, fontSize: 12 },
      formatter: (params: { dataIndex: number }[]) => {
        const at = params[0]?.dataIndex;
        if (at === undefined) return "";
        return [view.items[at], ...view.series.map((track) => `${track.name}  ${label(track.points[at]) || "Missing"}`)].join("\n");
      },
    },
  };
}
