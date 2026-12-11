"use client";

import { lazy, Suspense } from "react";

/** CopilotKit's Chart props, which the model writes against CopilotKit's own Chart schema. */
export type ChartProps = {
  chartType?: "bar" | "line" | "area" | "scatter" | "pie" | "donut";
  data?: Record<string, unknown>[];
  xKey?: string;
  series?: (string | { key: string; label?: string; color?: string })[];
  stacked?: boolean;
  layout?: "vertical" | "horizontal";
  yAxis?: { label?: string; min?: number; max?: number; width?: number };
  showDots?: boolean;
  barRadius?: number;
  innerRadius?: number | string;
  outerRadius?: number | string;
  startAngle?: number;
  endAngle?: number;
  cornerRadius?: number;
  paddingAngle?: number;
  showLabelLines?: boolean;
  height?: number;
  showLegend?: boolean;
  showGrid?: boolean;
  showTooltip?: boolean;
  showValueLabels?: boolean;
  format?: "number" | "currency" | "percent";
  currency?: string;
  title?: string;
};

export type Series = { key: string; label: string; color: string };

/** The columns' names for their reader, which the server sends in the first row. */
export const labelsOf = (props: ChartProps) => (props.data?.[0]?._labels ?? {}) as Record<string, string | undefined>;

const TEXT_TOKENS = ["default", "prose", "primary", "emphasis", "secondary", "tertiary", "success", "info", "warning", "caution", "danger", "discovery"];
const colorOf = (value: string | undefined, index: number) =>
  value === undefined ? `var(--a2ui-chart-${(index % 6) + 1})` : TEXT_TOKENS.includes(value) ? `var(--a2ui-color-text-${value})` : value;

/** The series with a label and a color each, or every number field of the first row, as CopilotKit's Chart reads them. */
export function seriesOf(props: ChartProps): Series[] {
  const data = props.data ?? [];
  const first = data[0];
  const labels = labelsOf(props);
  const listed = props.series?.length ? props.series : first ? Object.keys(first).filter((key) => key !== props.xKey && typeof first[key] === "number") : [];
  return listed.map((item, index) => {
    const entry = typeof item === "string" ? { key: item } : item;
    return { key: entry.key, label: ("label" in entry && entry.label) || labels[entry.key] || entry.key, color: colorOf("color" in entry ? entry.color : undefined, index) };
  });
}

/** The decimals a number's text shows. */
const placesOf = (text: string) => (text.split(".")[1] ?? "").replace(/\D.*$/, "").length;

/** A value as its source writes it: the text the server sends beside it, else the number in English notation. */
export function shownValue(props: ChartProps, row: Record<string, unknown> | undefined, key: string, value: unknown): string {
  if (typeof value !== "number") return String(value ?? "");
  const text = row?.[`${key}_shown`];
  const places = typeof text === "string" ? placesOf(text) : undefined;
  if (props.format === "percent" || props.format === "currency") {
    const style = props.format === "percent" ? "percent" : "currency";
    const digits = places === undefined ? undefined : Math.max(0, props.format === "percent" ? places - 2 : places);
    return new Intl.NumberFormat("en-US", { style, currency: props.currency ?? "USD", minimumFractionDigits: digits, maximumFractionDigits: digits ?? 2 }).format(value);
  }
  return typeof text === "string" ? text : new Intl.NumberFormat("en-US", { maximumFractionDigits: 6 }).format(value);
}

const ChartView = lazy(() => import("./chart-view"));

function ReaderTable({ props, series }: { props: ChartProps; series: Series[] }) {
  const data = props.data ?? [];
  return (
    <table className="sr-only">
      <thead>
        <tr>{props.xKey ? <th scope="col">{labelsOf(props)[props.xKey] ?? ""}</th> : null}{series.map((item) => <th key={item.key} scope="col">{item.label}</th>)}</tr>
      </thead>
      <tbody>
        {data.map((row, index) => (
          <tr key={index}>
            {props.xKey ? <th scope="row">{[typeof row[props.xKey] === "number" && row._name, shownValue(props, row, props.xKey, row[props.xKey])].filter(Boolean).join(": ")}</th> : null}
            {series.map((item) => <td key={item.key}>{shownValue(props, row, item.key, row[item.key])}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** CopilotKit's Chart on Recharts with whole category labels, straight lines, round axis steps and each value as its source writes it. */
export function AppChart(props: ChartProps) {
  const series = seriesOf(props);
  const height = props.height ?? 240;
  return (
    <figure data-a2ui-std="" className="relative m-0 w-full min-w-0">
      {props.title ? <figcaption className="mb-2 text-sm font-semibold">{props.title}</figcaption> : null}
      <div aria-hidden="true" data-a2ui-chart={props.chartType ?? "bar"} className="w-full overflow-x-auto" style={{ minHeight: height }}>
        <Suspense fallback={<div data-chart-pending="" className="rounded-lg bg-muted" style={{ height }} />}>
          <ChartView props={props} series={series} />
        </Suspense>
      </div>
      <ReaderTable props={props} series={series} />
    </figure>
  );
}
