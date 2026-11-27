"use client";

import type { ECBasicOption } from "echarts/types/dist/shared";
import { ChartLine, Maximize2, PanelRightOpen, Table2 } from "lucide-react";
import { type KeyboardEvent, useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useViewState } from "@/features/chat/chat-runtime";
import { DrillDownBar, type DrillTarget } from "@/features/chat/drill-down-bar";
import { EChartsCanvas } from "@/features/chat/echarts-canvas";
import { CellAddress, DataControls, FigureCaption, FrameControls, InsightStrip, useSnapshotDownload } from "@/features/chat/frame-controls";
import { useChartPalette, useReducedMotion } from "@/lib/echarts-theme";
import { downloadCsv, lineGrid, ticks } from "@/lib/figure-grid";
import type { FigureLine, LineFigure } from "@/lib/figures";
import { cn } from "@/lib/utils";
import type { ControlState } from "@/lib/visualizations";

const HEIGHT = 236;
const CHAR = 7;
const LABEL_GAP = 54;
const escapeHtml = (text: string) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
type LineLens = "actual" | "delta" | "indexed";

function lineInsightItems(figure: LineFigure): { label: string; value: string }[] {
  const info = figure.insights;
  if (!info) return [];
  const lastPeriod = figure.periods.at(-1) ?? "";
  const items: { label: string; value: string }[] = [];
  if (info.largest_move) items.push({ label: "Largest change", value: `${info.largest_move.name} ${info.largest_move.delta_text}` });
  if (info.highest_latest) items.push({ label: `Highest (${lastPeriod})`, value: `${info.highest_latest.label} (${info.highest_latest.shown})` });
  if (info.lowest_latest) items.push({ label: `Lowest (${lastPeriod})`, value: `${info.lowest_latest.label} (${info.lowest_latest.shown})` });
  return items;
}

function transformedSeries(line: FigureLine, lens: LineLens): (number | null)[] {
  if (lens === "actual") return line.values;
  const first = line.values.find((v): v is number => v !== null);
  if (first === undefined) return line.values;
  if (lens === "delta") return line.values.map((v) => v === null ? null : +(v - first).toFixed(4));
  if (first <= 0) return line.values.map(() => null);
  return line.values.map((v) => v === null ? null : +((v / first) * 100).toFixed(2));
}

/** A line figure rendered with Apache ECharts SVG whose points carry the workbook's displayed text and cells. */
export function LineFigureView({
  id,
  figure,
  embedded = false,
  inCanvas = false,
  onFocus,
  onExpand,
  onOpenCanvas,
  onDrillDown,
  onElementSelect,
}: {
  id: string;
  figure: LineFigure;
  embedded?: boolean;
  inCanvas?: boolean;
  onFocus?: () => void;
  onExpand?: () => void;
  onOpenCanvas?: () => void;
  onDrillDown?: (question: string) => void;
  onElementSelect?: (label: string) => void;
}) {
  const controls = useViewState();
  const [state, setState] = useState<ControlState>(() => controls.read(id));
  useEffect(() => controls.watch(id, () => setState({ ...controls.read(id) })), [controls, id]);
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(figure.headline || figure.title);
  const plot = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [active, setActive] = useState<number | null>(null);
  const [drill, setDrill] = useState<DrillTarget | null>(null);
  const titleId = useId();
  const palette = useChartPalette(captured);
  const reducedMotion = useReducedMotion();
  const table = state.view === "table";
  const cells = state.cells === true;

  useEffect(() => {
    const node = plot.current;
    if (!node) return;
    setWidth(Math.floor(node.clientWidth));
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(node);
    return () => observer.disconnect();
  }, [table]);

  const last = figure.periods.length - 1;
  const deltaByName = new Map((figure.insights?.series_deltas ?? []).map((item) => [item.name, item]));
  const highlights = embedded ? [] : lineInsightItems(figure);
  const hasHighlight = Boolean(figure.highlight && figure.lines.some((item) => item.name === figure.highlight));

  const canIndex = figure.lines.some((item) => {
    const first = item.values.find((v): v is number => v !== null);
    return first !== undefined && first > 0;
  });
  const lenses: { id: LineLens; label: string }[] = [
    { id: "actual", label: "Actual" },
    { id: "delta", label: "Change" },
    ...(canIndex ? [{ id: "indexed" as const, label: "Indexed" }] : []),
  ];
  const rawLens = typeof state.lens === "string" ? state.lens : "actual";
  const lens: LineLens = lenses.some((item) => item.id === rawLens) ? (rawLens as LineLens) : "actual";
  const axisUnit = lens === "indexed" ? "Index (100)" : lens === "delta" && figure.unit === "%" ? "pp" : figure.unit ?? "";

  const option: ECBasicOption | null = !palette || table ? null : (() => {
    const plottedLines = figure.lines.map((item) => transformedSeries(item, lens));
    const values = plottedLines.flatMap((vals) => vals.filter((value): value is number => value !== null));
    const lowBound = lens === "indexed" ? Math.min(100, ...values) : Math.min(0, ...values);
    const highBound = lens === "indexed" ? Math.max(100, ...values) : Math.max(0, ...values);
    const scale = ticks(lowBound, highBound);
    const low = scale[0];
    const high = scale.at(-1) ?? 1;
    const interval = scale.length > 1 ? +(scale[1] - scale[0]).toFixed(10) : undefined;
    const usableWidth = Math.max(180, width - 48);
    const gap = Math.max(LABEL_GAP, Math.max(...figure.periods.map((period) => period.length)) * CHAR + 12);
    const step = Math.max(1, Math.ceil((figure.periods.length * gap) / usableWidth));

    let seriesColorIndex = 0;
    const series = figure.lines.map((item, sIdx) => {
      const isBaseline = Boolean(figure.baseline && item.name === figure.baseline);
      const isHighlighted = Boolean(figure.highlight && item.name === figure.highlight);
      const color = isBaseline ? palette.mutedForeground : palette.series[seriesColorIndex++ % palette.series.length];
      const faded = hasHighlight && !isHighlighted && !isBaseline;
      return {
        name: item.name,
        type: "line",
        connectNulls: false,
        showSymbol: true,
        symbol: "circle",
        symbolSize: isBaseline ? 5 : isHighlighted ? 8 : 6,
        data: plottedLines[sIdx],
        lineStyle: {
          color,
          width: isBaseline ? 1.5 : isHighlighted ? 3 : 2.2,
          type: isBaseline ? "dashed" : "solid",
          opacity: faded ? 0.35 : 1,
        },
        itemStyle: { color, opacity: faded ? 0.35 : 1 },
        emphasis: { focus: "series" },
      };
    });

    return {
      animation: !reducedMotion,
      animationDuration: 320,
      textStyle: { fontFamily: palette.fontFamily, color: palette.foreground },
      grid: { left: 8, right: 16, top: axisUnit ? 26 : 14, bottom: 24, containLabel: true },
      tooltip: {
        trigger: "axis",
        confine: true,
        axisPointer: { type: "line", lineStyle: { color: palette.mutedForeground, type: "dashed" } },
        backgroundColor: palette.popover,
        borderColor: palette.border,
        borderWidth: 1,
        textStyle: { color: palette.popoverForeground, fontSize: 12 },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [params];
          const first = list[0] as { dataIndex?: number } | undefined;
          const at = typeof first?.dataIndex === "number" ? first.dataIndex : undefined;
          if (at === undefined) return "";
          const head = `<div style="font-weight:600;margin-bottom:4px">${escapeHtml(figure.periods[at])}</div>`;
          let cIdx = 0;
          const rows = figure.lines.map((item, sIdx) => {
            const isBase = Boolean(figure.baseline && item.name === figure.baseline);
            const color = isBase ? palette.mutedForeground : palette.series[cIdx++ % palette.series.length];
            const val = item.values[at];
            const disp = val === null ? "Missing" : item.shown[at] ?? String(val);
            const lensVal = plottedLines[sIdx][at];
            const lensNote = lens === "indexed" && lensVal !== null
              ? ` (idx ${lensVal.toFixed(1)})`
              : lens === "delta" && lensVal !== null
                ? ` (${lensVal > 0 ? "+" : ""}${lensVal.toFixed(1)}${figure.unit === "%" ? " pp" : ""})`
                : "";
            const cell = item.cells[at] ? ` · ${escapeHtml(`${figure.source.worksheet} ${item.cells[at]}`.trim())}` : "";
            const dot = `<span style="display:inline-block;width:8px;height:8px;border-radius:99px;margin-right:6px;background:${color}"></span>`;
            return `<div>${dot}${escapeHtml(item.name)}: <strong>${escapeHtml(disp)}</strong>${escapeHtml(lensNote)}<span style="opacity:.7;font-size:11px">${cell}</span></div>`;
          });
          return head + rows.join("");
        },
      },
      xAxis: {
        type: "category",
        data: figure.periods,
        boundaryGap: false,
        axisLine: { lineStyle: { color: palette.border } },
        axisTick: { show: false },
        axisLabel: {
          color: palette.mutedForeground,
          fontSize: 11,
          hideOverlap: true,
          interval: step > 1 ? (index: number) => index === last || (index % step === 0 && last - index >= step) : 0,
        },
      },
      yAxis: {
        type: "value",
        min: low,
        max: high,
        interval,
        name: axisUnit,
        nameLocation: "end",
        nameGap: 10,
        nameTextStyle: { color: palette.mutedForeground, fontSize: 11, align: "right" },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: palette.mutedForeground, fontSize: 11 },
        splitLine: { lineStyle: { color: palette.border, type: "dashed" } },
      },
      series,
    };
  })();

  function change(next: ControlState) {
    setState(next);
    void controls.write(id, next).catch(() => undefined);
  }
  function key(event: KeyboardEvent<HTMLDivElement>) {
    const moves: Record<string, number> = { ArrowLeft: (active ?? 1) - 1, ArrowRight: (active ?? -1) + 1, Home: 0, End: last };
    if (event.key === "Escape") return setActive(null);
    if (!(event.key in moves)) return;
    event.preventDefault();
    setActive(Math.min(last, Math.max(0, moves[event.key])));
  }
  const grid = () => lineGrid(figure, cells);
  const where = (cell: string | null) => cell ? `${figure.source.worksheet} ${cell}`.trim() : undefined;

  let legendColor = 0;
  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className={cn("grid gap-3 rounded-xl border bg-card", embedded ? "p-3" : "p-4")} data-figure={id}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <FigureCaption titleId={titleId} title={figure.title} headline={figure.headline} subtitle={figure.subtitle} unit={figure.unit} source={figure.source} cells={figure.lines.flatMap((item) => item.cells)} />
        {!table && lenses.length > 1 && (
          <div role="group" aria-label="Analytical lens" data-lens className="inline-flex shrink-0 rounded-md border bg-muted/40 p-0.5 text-[11px]">
            {lenses.map((item) => (
              <button
                key={item.id}
                type="button"
                aria-pressed={lens === item.id}
                onClick={() => change({ ...state, lens: item.id })}
                className={cn(
                  "rounded px-2 py-0.5 font-medium transition-colors",
                  lens === item.id ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
        )}
      </div>
      <InsightStrip items={highlights} />
      {table ? <div tabIndex={0} className="overflow-x-auto"><table className="w-full text-sm">
        <caption className="sr-only">{figure.title}</caption>
        <thead><tr className="border-b bg-muted/40 text-xs text-muted-foreground"><th scope="col" className="px-2 py-1.5 text-left font-medium">{figure.category}</th>
          {figure.periods.map((period, at) => <th key={at} scope="col" className="px-2 py-1.5 text-right font-medium">{period}</th>)}</tr></thead>
        <tbody>{figure.lines.map((item) => <tr key={item.row} className="border-b last:border-0 hover:bg-muted/30">
          <th scope="row" className="px-2 py-1.5 text-left font-normal wrap-break-word">{item.name}</th>
          {item.values.map((value, at) => <td key={at} title={where(item.cells[at])} data-cell={item.cells[at] ?? undefined} className="px-2 py-1.5 text-right tabular-nums whitespace-nowrap">
            {value === null ? <span className="text-muted-foreground">Missing</span> : item.shown[at]}<CellAddress cell={item.cells[at]} shown={cells} />
          </td>)}
        </tr>)}</tbody>
      </table></div> : <div ref={plot} className="grid min-w-0 gap-1.5">
        <EChartsCanvas
          option={option}
          height={HEIGHT}
          ariaLabel={`${figure.headline || figure.title}. Arrow keys read out each period.`}
          activeIndex={active}
          onKeyDown={key}
          onBlur={() => setActive(null)}
          onHoverIndex={setActive}
          onElementClick={(clicked) => {
            const line = figure.lines[clicked.seriesIndex];
            if (!line) return;
            if (onElementSelect) onElementSelect(line.name);
            else if (onDrillDown) setDrill({ label: line.name, value: line.shown[clicked.dataIndex], cell: line.cells[clicked.dataIndex] });
          }}
        />
        <p aria-live="polite" className="min-h-4 text-xs text-muted-foreground tabular-nums">
          {active !== null && <><span className="font-medium text-foreground">{figure.periods[active]}</span>{figure.lines.map((item) =>
            <span key={item.row}> · {item.name} {item.values[active] === null ? "missing" : item.shown[active]}{cells && item.cells[active] ? ` (${item.cells[active]})` : ""}</span>)}</>}
        </p>
      </div>}
      {!table && <ul aria-label="Lines" className="grid gap-x-6 gap-y-1.5 text-xs sm:grid-cols-2">
        {figure.lines.map((item) => {
          const isBaseline = Boolean(figure.baseline && item.name === figure.baseline);
          const colorToken = isBaseline ? "var(--muted-foreground)" : `var(--chart-${(legendColor++ % 5) + 1})`;
          const latest = item.values.findLastIndex((value) => value !== null);
          const delta = deltaByName.get(item.name);
          return <li key={item.row}
            onClick={() => {
              if (onElementSelect) onElementSelect(item.name);
              else if (onDrillDown) setDrill({ label: item.name, value: latest >= 0 ? item.shown[latest] : null, cell: latest >= 0 ? item.cells[latest] : null });
            }}
            className={cn("flex min-w-0 items-baseline gap-1.5 rounded px-1 -mx-1", (onElementSelect || onDrillDown) && "cursor-pointer hover:bg-muted/50")}>
            {isBaseline
              ? <span aria-hidden className="w-3 shrink-0 -translate-y-0.5 border-t-2 border-dashed border-muted-foreground" />
              : <span aria-hidden className="size-2.5 shrink-0 translate-y-px rounded-sm" style={{ backgroundColor: colorToken }} />}
            <span className="min-w-0">{item.name}</span>
            {latest >= 0 && <span className="ml-auto flex shrink-0 items-baseline gap-1.5 pl-2 font-medium tabular-nums" title={where(item.cells[latest])}>
              <span>{latest < last && <span className="font-normal text-muted-foreground">{figure.periods[latest]} </span>}{item.shown[latest]}<CellAddress cell={item.cells[latest]} shown={cells} /></span>
              {delta && <span data-delta className="rounded bg-muted px-1 py-0.5 text-[11px] font-normal text-muted-foreground">{delta.delta_text}</span>}
            </span>}
          </li>;
        })}
      </ul>}
      {drill && onDrillDown && <DrillDownBar target={drill} source={figure.source} onDrillDown={onDrillDown} onClear={() => setDrill(null)} />}
      {figure.caveats.length > 0 && <ul className="grid gap-0.5 text-xs text-muted-foreground">{figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}</ul>}
    </figure>
    {!embedded && <FrameControls label="Figure controls" download={{ busy, run, csv: () => downloadCsv(grid()) }} onAdjust={onFocus} own={<>
      <DataControls cells={cells} onCells={() => change({ ...state, cells: !cells })} grid={grid} copy={table} />
      <Button size="xs" variant="ghost" aria-pressed={table} onClick={() => change({ ...state, view: table ? "chart" : "table" })}>
        {table ? <ChartLine /> : <Table2 />} {table ? "Chart" : "Table"}
      </Button></>}>
      {!inCanvas && onOpenCanvas && <Button size="icon-xs" variant="ghost" aria-label="Open in Insight Canvas" title="Open in Insight Canvas" onClick={onOpenCanvas} className="hidden lg:inline-flex"><PanelRightOpen /></Button>}
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>}
  </div>;
}
