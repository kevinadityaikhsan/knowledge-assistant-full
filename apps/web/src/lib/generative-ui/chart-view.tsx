"use client";

import { scaleLinear } from "d3-scale";
import { type ComponentProps, type ReactNode, useLayoutEffect, useRef, useState } from "react";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, DefaultTooltipContent, LabelList, Legend, Line, LineChart, Pie, PieChart, Rectangle, ResponsiveContainer, Scatter, ScatterChart, Text, Tooltip, XAxis, YAxis } from "recharts";

import { type ChartProps, labelsOf, type Series, shownValue } from "./chart";

const TEXT = "var(--a2ui-color-text-secondary)";
const GRID = "var(--a2ui-color-border-subtle)";
const AXIS = "var(--a2ui-color-border-default)";
// A character of the 12 px axis text, as wide as the app's font draws its widest common letters.
const CHARACTER = 6.6;
const LINE = 14;
// Recharts' Text measures words with its style copied onto a page element, where a size needs its unit.
const SMALL = { fontSize: "12px" };

type Row = Record<string, unknown>;

/** An axis over the values, widened to round ends with as many steps of 1, 2 or 5 times a power of ten as its room holds. */
function axisOf(values: number[], fromZero: boolean, room: number, min?: number, max?: number) {
  let low = min ?? Math.min(fromZero ? 0 : Infinity, ...values);
  let high = max ?? Math.max(fromZero ? 0 : -Infinity, ...values);
  // A margin below zero would give counts and shares values they cannot have.
  const floor = low >= 0 ? 0 : -Infinity;
  if (low === high) [low, high] = [low - 1, high + 1];
  // An axis that does not start at zero keeps a margin, so no value sits on its edge.
  if (!fromZero && min === undefined) low = Math.max(floor, low - (high - low) * 0.15);
  if (!fromZero && max === undefined) high += (high - low) * 0.15;
  const count = Math.max(2, Math.min(6, Math.floor(room / 64)));
  const scale = scaleLinear().domain([low, high]);
  if (min === undefined && max === undefined) scale.nice(count);
  const ticks = scale.ticks(count);
  const step = ticks.length > 1 ? Math.abs(ticks[1] - ticks[0]) : 1;
  return { domain: scale.domain() as [number, number], ticks, places: Math.max(0, -Math.floor(Math.log10(step) + 1e-9)) };
}

function tickText(props: ChartProps, places: number) {
  const style = props.format === "percent" ? "percent" : props.format === "currency" ? "currency" : "decimal";
  const digits = props.format === "percent" ? Math.max(0, places - 2) : places;
  const format = new Intl.NumberFormat("en-US", { style, currency: props.currency ?? "USD", minimumFractionDigits: digits, maximumFractionDigits: digits });
  return (value: number) => format.format(value);
}

function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const node = ref.current!;
    const observer = new ResizeObserver(() => setWidth(node.clientWidth));
    observer.observe(node);
    setWidth(node.clientWidth);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

/** A category label wrapped onto as many lines as its width needs, never shortened. */
function CategoryTick({ x, y, payload, width, anchor }: { x?: number; y?: number; payload?: { value: unknown }; width: number; anchor: "end" | "middle" }) {
  return <Text x={x} y={y} width={width} textAnchor={anchor} verticalAnchor={anchor === "end" ? "middle" : "start"} style={SMALL} fill={TEXT} lineHeight={LINE}>{String(payload?.value ?? "")}</Text>;
}

/** The name of a horizontal value axis, wrapped below its numbers. */
function AxisTitle({ text, width, viewBox }: { text: string; width: number; viewBox?: { x: number; y: number; width: number } }) {
  return viewBox ? <Text x={viewBox.x + viewBox.width / 2} y={viewBox.y + 30} width={width} textAnchor="middle" verticalAnchor="start" style={SMALL} fill={TEXT} lineHeight={LINE}>{text}</Text> : null;
}

let canvas: CanvasRenderingContext2D | null | undefined;

/** A 12 px text's width as the browser draws it, which Recharts' Text measures to wrap it. */
function widthOf(text: string): number {
  canvas ??= document.createElement("canvas").getContext("2d");
  if (!canvas) return text.length * CHARACTER;
  canvas.font = `12px ${getComputedStyle(document.body).fontFamily}`;
  return canvas.measureText(text).width;
}

/** The lines a label takes when wrapped word by word, as Recharts' Text wraps it, in the width it is given. */
function linesOf(text: string, width: number): number {
  const space = widthOf(" ");
  let lines = 1, used = 0;
  for (const word of text.split(/\s+/).filter(Boolean)) {
    const length = Math.min(widthOf(word), width);
    if (used && used + space + length > width) { lines += 1; used = length; } else used += (used ? space : 0) + length;
  }
  return lines;
}

export default function ChartView({ props, series }: { props: ChartProps; series: Series[] }) {
  const [ref, width] = useWidth();
  return <div ref={ref} className="w-full">{width > 0 ? <Drawn props={props} series={series} width={width} /> : null}</div>;
}

function Drawn({ props, series, width }: { props: ChartProps; series: Series[]; width: number }) {
  const data = (props.data ?? []) as Row[];
  const chartType = props.chartType ?? "bar";
  const xKey = props.xKey;
  const valueOf = (key: string, value: unknown, row?: Row) => shownValue(props, row, key, value);
  const numeric = chartType === "scatter" && xKey !== undefined && data.length > 0 && data.every((row) => typeof row[xKey] === "number");
  const tooltip = (props.showTooltip ?? true) ? (
    <Tooltip
      content={numeric ? (shown) => <DefaultTooltipContent {...shown} label={String((shown.payload[0]?.payload as Row | undefined)?._name ?? "")} /> : undefined}
      formatter={(value, name, item) => [valueOf(String(item.dataKey), value, item.payload as Row), name]}
      contentStyle={{ borderRadius: 10, border: `1px solid ${GRID}`, fontSize: 13 }}
    />
  ) : null;
  const legendShown = props.showLegend ?? (chartType === "pie" || chartType === "donut" || series.length > 1);
  const legend = legendShown ? <Legend iconType="circle" iconSize={8} wrapperStyle={{ paddingTop: 8, fontSize: 13 }} /> : null;
  // An unstacked bar of zero has no height to show, so it is labelled when other values are not.
  const zeros = props.showValueLabels === undefined && chartType === "bar" && !props.stacked;
  // Recharts drops a bar of no height with its label unless the bar has a shape of its own.
  const shape = zeros ? (bar: ComponentProps<typeof Rectangle>) => <Rectangle {...bar} /> : undefined;
  const label = (key: string, position: "right" | "top") =>
    props.showValueLabels || zeros ? (
      <LabelList position={position} fontSize={11} fill={TEXT} valueAccessor={(entry: { payload?: Row }) => (props.showValueLabels || entry.payload?.[key] === 0 ? valueOf(key, entry.payload?.[key], entry.payload) : undefined)} />
    ) : null;

  if (chartType === "pie" || chartType === "donut") {
    const first = series[0];
    const height = props.height ?? 240;
    return (
      <ResponsiveContainer width="100%" height={height}>
        <PieChart>
          {first ? (
            <Pie
              data={data} dataKey={first.key} nameKey={xKey ?? "name"} isAnimationActive={false}
              innerRadius={props.innerRadius ?? (chartType === "donut" ? "55%" : 0)} outerRadius={props.outerRadius ?? "72%"}
              startAngle={props.startAngle ?? 90} endAngle={props.endAngle ?? -270} cornerRadius={props.cornerRadius} paddingAngle={props.paddingAngle}
              label={props.showValueLabels !== false ? (entry: { value?: unknown; payload?: Row }) => valueOf(first.key, entry.value, entry.payload) : undefined}
              labelLine={props.showValueLabels !== false ? (props.showLabelLines ?? true) : false}
            >
              {data.map((_, index) => <Cell key={index} fill={`var(--a2ui-chart-${(index % 6) + 1})`} />)}
            </Pie>
          ) : null}
          {tooltip}{legend}
        </PieChart>
      </ResponsiveContainer>
    );
  }

  const stacked = props.stacked ? "stack" : undefined;
  const numbers = (keys: string[]) => data.flatMap((row) => keys.map((key) => row[key])).filter((value): value is number => typeof value === "number");
  const totals = stacked ? data.map((row) => series.reduce((sum, item) => sum + (typeof row[item.key] === "number" ? (row[item.key] as number) : 0), 0)) : numbers(series.map((item) => item.key));
  const fromZero = chartType === "bar" || chartType === "area";
  const horizontal = props.layout === "horizontal";
  const values = axisOf(totals, fromZero, horizontal ? width * 0.55 : (props.height ?? 240) * 1.4, props.yAxis?.min, props.yAxis?.max);
  const valueTick = tickText(props, values.places);
  // Cutting the drawing at the axis would halve the dots that lie on it.
  const cuts = totals.some((value) => value < values.domain[0] || value > values.domain[1]);
  const valueAxis = { type: "number" as const, domain: values.domain, ticks: values.ticks, interval: 0 as const, tickFormatter: valueTick, tick: { fontSize: 12, fill: TEXT }, tickLine: false, allowDataOverflow: cuts };
  const titleOf = (vertical: boolean) => (props.yAxis?.label ? { value: props.yAxis.label, angle: vertical ? -90 : 0, position: vertical ? ("insideLeft" as const) : ("insideBottom" as const), offset: vertical ? 12 : 4, style: { textAnchor: "middle" as const, fill: TEXT, fontSize: 12 } } : undefined);
  const grid = (props.showGrid ?? true) ? <CartesianGrid strokeDasharray="3 3" stroke={GRID} vertical={horizontal} horizontal={!horizontal} /> : null;
  const categories = data.map((row) => String(row[xKey ?? ""] ?? ""));
  const valueWidth = Math.max(40, ...values.ticks.map((tick) => valueTick(tick).length * CHARACTER + 12)) + (props.yAxis?.label && !horizontal ? 18 : 0);
  const dots = props.showDots ?? data.length <= 15;
  const Frame = chartType === "line" ? LineChart : chartType === "area" ? AreaChart : chartType === "scatter" ? ScatterChart : BarChart;
  const markOf = (item: Series, at: "right" | "top"): ReactNode => {
    const dot = dots ? { r: 3, strokeWidth: 0, fill: item.color } : false;
    const shared = { dataKey: item.key, name: item.label, isAnimationActive: false };
    switch (chartType) {
      case "line": return <Line key={item.key} {...shared} type="linear" stroke={item.color} strokeWidth={2} dot={dot}>{label(item.key, at)}</Line>;
      case "area": return <Area key={item.key} {...shared} type="linear" stroke={item.color} fill={item.color} fillOpacity={0.2} stackId={stacked} dot={dot}>{label(item.key, at)}</Area>;
      case "scatter": return <Scatter key={item.key} {...shared} fill={item.color} />;
      default: return <Bar key={item.key} {...shared} fill={item.color} stackId={stacked} shape={shape} radius={stacked ? 0 : (props.barRadius ?? (at === "right" ? [0, 4, 4, 0] : [4, 4, 0, 0]))}>{label(item.key, at)}</Bar>;
    }
  };

  if (horizontal) {
    const longest = Math.max(4, ...categories.map((text) => text.length));
    const labelWidth = props.yAxis?.width ?? Math.min(Math.round(width * 0.4), Math.ceil(longest * CHARACTER) + 12);
    const lines = Math.max(...categories.map((text) => linesOf(text, labelWidth - 8)));
    const band = Math.max(28, lines * LINE + 10) * (stacked || chartType !== "bar" ? 1 : Math.max(1, series.length * 0.7));
    const height = Math.max(props.height ?? 0, data.length * band + (props.yAxis?.label ? 48 : 28) + (legendShown ? 32 : 0));
    const marks = series.map((item) => markOf(item, "right"));
    return (
      <ResponsiveContainer width="100%" height={height}>
        <Frame data={data} layout="vertical" margin={{ top: 8, right: props.showValueLabels ? 48 : 24, bottom: 0, left: 0 }}>
          {grid}
          <XAxis {...valueAxis} axisLine={{ stroke: AXIS }} label={titleOf(false)} height={props.yAxis?.label ? 48 : 24} />
          <YAxis type="category" dataKey={xKey} width={labelWidth} interval={0} tickLine={false} axisLine={false} tick={<CategoryTick width={labelWidth - 8} anchor="end" />} />
          {tooltip}{legend}{marks}
        </Frame>
      </ResponsiveContainer>
    );
  }

  const plot = Math.max(80, width - valueWidth - 24);
  const per = data.length ? plot / data.length : plot;
  const categoryLines = Math.max(1, ...categories.map((text) => linesOf(text, per - 6)));
  const across = numeric ? axisOf(numbers([xKey!]), false, plot) : null;
  const acrossTitle = (numeric && labelsOf(props)[xKey!]) || "";
  const acrossTitleHeight = acrossTitle ? linesOf(acrossTitle, plot) * LINE + 8 : 0;
  const categoryAxis = across
    ? <XAxis type="number" dataKey={xKey} name={acrossTitle || xKey} domain={across.domain} ticks={across.ticks} tickFormatter={tickText({}, across.places)} tick={{ fontSize: 12, fill: TEXT }} tickLine={false} axisLine={{ stroke: AXIS }} height={30 + acrossTitleHeight} label={<AxisTitle text={acrossTitle} width={plot} />} />
    : <XAxis dataKey={xKey} interval={chartType === "bar" ? 0 : "preserveStartEnd"} padding={chartType === "bar" ? undefined : { left: 16, right: 16 }} tickLine={false} axisLine={{ stroke: AXIS }} height={categoryLines * LINE + 12} tick={<CategoryTick width={Math.max(per - 6, 40)} anchor="middle" />} />;
  const height = (props.height ?? 240) + (categoryLines - 1) * LINE + acrossTitleHeight;
  const marks = series.map((item) => markOf(item, "top"));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <Frame data={data} margin={{ top: props.showValueLabels ? 20 : 8, right: 16, bottom: 0, left: 0 }}>
        {grid}
        {categoryAxis}
        <YAxis {...valueAxis} axisLine={false} width={valueWidth} label={titleOf(true)} />
        {tooltip}{legend}{marks}
      </Frame>
    </ResponsiveContainer>
  );
}
