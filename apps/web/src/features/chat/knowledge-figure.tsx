"use client";

import type { ActivityMessage } from "@ag-ui/core";
import type { ECBasicOption } from "echarts/types/dist/shared";
import { ArrowDownWideNarrow, ChartBar, ListFilter, ListOrdered, Maximize2, PanelRightOpen, Table2 } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { useViewState } from "@/features/chat/chat-runtime";
import { DashboardFigureView } from "@/features/chat/dashboard-figure";
import { DrillDownBar, type DrillTarget } from "@/features/chat/drill-down-bar";
import { EChartsCanvas } from "@/features/chat/echarts-canvas";
import { CellAddress, DataControls, FigureCaption, FrameControls, InsightStrip, useSnapshotDownload } from "@/features/chat/frame-controls";
import { LineFigureView } from "@/features/chat/line-figure";
import { MatrixFigureView } from "@/features/chat/matrix-figure";
import { TableFigureView } from "@/features/chat/table-figure";
import { useChartPalette, useReducedMotion } from "@/lib/echarts-theme";
import { barGrid, downloadCsv, ticks } from "@/lib/figure-grid";
import type { BarFigure, FigureContent } from "@/lib/figures";
import { cn } from "@/lib/utils";
import type { ControlState } from "@/lib/visualizations";

const escapeHtml = (text: string) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
type BarLens = "actual" | "share" | "baseline";

export function KnowledgeFigure({
  activity,
  inCanvas = false,
  onFocus,
  onExpand,
  onOpenCanvas,
  onDrillDown,
}: {
  activity: ActivityMessage;
  inCanvas?: boolean;
  onFocus?: () => void;
  onExpand?: () => void;
  onOpenCanvas?: () => void;
  onDrillDown?: (question: string) => void;
}) {
  const content = activity.content as FigureContent;
  if (content.status === "pending") {
    return <div role="status" className="h-56 animate-pulse rounded-xl border bg-muted/40 p-4 text-sm text-muted-foreground motion-reduce:animate-none">Drawing the figure…</div>;
  }
  if (content.status === "refused") return <p role="status" className="rounded-lg border px-3 py-2 text-sm text-muted-foreground">{content.note}</p>;
  if (content.kind === "dashboard") {
    return (
      <DashboardFigureView
        id={activity.id}
        figure={content}
        inCanvas={inCanvas}
        onFocus={onFocus}
        onExpand={onExpand}
        onOpenCanvas={onOpenCanvas}
        renderBar={(panelId, barContent, onPick) => (
          <ReadyFigure id={panelId} figure={barContent} embedded onElementSelect={onPick} />
        )}
      />
    );
  }
  if (content.kind === "line") {
    return <LineFigureView id={activity.id} figure={content} inCanvas={inCanvas} onFocus={onFocus} onExpand={onExpand} onOpenCanvas={onOpenCanvas} onDrillDown={onDrillDown} />;
  }
  if (content.kind === "table") {
    return <TableFigureView id={activity.id} figure={content} inCanvas={inCanvas} onFocus={onFocus} onExpand={onExpand} onOpenCanvas={onOpenCanvas} onDrillDown={onDrillDown} />;
  }
  if (content.kind === "matrix") {
    return <MatrixFigureView id={activity.id} figure={content} inCanvas={inCanvas} onFocus={onFocus} onExpand={onExpand} onOpenCanvas={onOpenCanvas} />;
  }
  return <ReadyFigure id={activity.id} figure={content} inCanvas={inCanvas} onFocus={onFocus} onExpand={onExpand} onOpenCanvas={onOpenCanvas} onDrillDown={onDrillDown} />;
}

/** The worksheet rows of the categories shown: the reader's choice, then an edit's, then all. */
function shownRows(figure: BarFigure, state: ControlState): Set<number> {
  const all = figure.categories.map((item) => item.row);
  const chosen = typeof state.rows === "string" ? state.rows.split(",").map(Number) : figure.selected ?? all;
  const kept = all.filter((row) => chosen.includes(row));
  return new Set(kept.length ? kept : all);
}

function ordered(figure: BarFigure, sort: string, shown: Set<number>): number[] {
  const rows = figure.categories.map((_, index) => index).filter((index) => shown.has(figure.categories[index].row));
  if (sort !== "largest") return rows;
  const values = figure.series[figure.order ?? 0].values;
  return [...rows].sort((a, b) => (values[b] ?? -Infinity) - (values[a] ?? -Infinity));
}

function insightItems(figure: BarFigure, visibleCount: number): { label: string; value: string }[] {
  const info = figure.insights;
  if (!info || visibleCount < 2) return [];
  const items: { label: string; value: string }[] = [];
  if (info.highest) items.push({ label: "Highest", value: `${info.highest.label} (${info.highest.shown})` });
  if (info.lowest) items.push({ label: "Lowest", value: `${info.lowest.label} (${info.lowest.shown})` });
  if (info.spread_text) items.push({ label: "Spread", value: `${info.spread_text}${info.multiple ? ` (${info.multiple}x)` : ""}` });
  if (info.baseline_label && info.baseline_shown) items.push({ label: "Baseline", value: `${info.baseline_label} (${info.baseline_shown})` });
  return items;
}

function ReadyFigure({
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
  figure: BarFigure;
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
  const { captured, busy: downloading, run: download } = useSnapshotDownload<HTMLElement>(figure.headline || figure.title);
  const titleId = useId();
  const palette = useChartPalette(captured);
  const reducedMotion = useReducedMotion();
  const [narrow, setNarrow] = useState(false);
  const [active, setActive] = useState<number | null>(null);
  const [drill, setDrill] = useState<DrillTarget | null>(null);
  useEffect(() => controls.watch(id, () => setState({ ...controls.read(id) })), [controls, id]);
  useEffect(() => {
    const node = captured.current;
    if (!node) return;
    const sync = () => setNarrow(node.clientWidth > 0 && node.clientWidth < 460);
    sync();
    const observer = new ResizeObserver(sync);
    observer.observe(node);
    return () => observer.disconnect();
  }, [captured]);

  const sort = typeof state.sort === "string" ? state.sort : figure.order === null ? "result" : "largest";
  const table = state.view === "table";
  const cells = state.cells === true;
  const shown = shownRows(figure, state);
  const rows = ordered(figure, sort, shown);
  const grid = () => barGrid(figure, cells, rows);
  const where = (cell: string | null) => cell ? `${figure.source.worksheet} ${cell}`.trim() : undefined;

  const baselineRow = figure.series.length === 1 && figure.baseline
    ? rows.find((row) => figure.categories[row].label === figure.baseline) ?? null
    : null;
  const plotted = baselineRow !== null && rows.length >= 3 ? rows.filter((row) => row !== baselineRow) : rows;
  const baselineValue = baselineRow !== null && plotted.length !== rows.length ? figure.series[0].values[baselineRow] : null;
  const baselineShown = baselineRow !== null && plotted.length !== rows.length ? figure.series[0].shown[baselineRow] : null;
  const baselineLabel = baselineRow !== null && plotted.length !== rows.length ? figure.categories[baselineRow].label : null;

  const singlePositive = figure.series.length === 1 && plotted.length >= 2 && plotted.every((r) => (figure.series[0].values[r] ?? 0) > 0);
  const shareTotal = singlePositive ? plotted.reduce((sum, r) => sum + (figure.series[0].values[r] ?? 0), 0) : 0;
  const lenses: { id: BarLens; label: string }[] = [{ id: "actual", label: "Actual" }];
  if (singlePositive) lenses.push({ id: "share", label: "% Share" });
  if (baselineValue !== null) lenses.push({ id: "baseline", label: "vs Baseline" });
  const rawLens = typeof state.lens === "string" ? state.lens : "actual";
  const lens: BarLens = lenses.some((item) => item.id === rawLens) ? (rawLens as BarLens) : "actual";

  const chartHeight = Math.max(168, plotted.length * (figure.series.length > 1 ? 54 : 42) + (baselineValue !== null && lens === "actual" ? 68 : 48));
  const highlights = embedded ? [] : insightItems(figure, rows.length);

  function transform(value: number | null): number | null {
    if (value === null) return null;
    if (lens === "share" && shareTotal > 0) return +((value / shareTotal) * 100).toFixed(2);
    if (lens === "baseline" && baselineValue !== null) return +(value - baselineValue).toFixed(4);
    return value;
  }

  function formatLabel(value: number | null, shownText: string | null, cell: string | null): string {
    if (value === null) return "Missing";
    let text = shownText ?? "";
    if (lens === "share" && shareTotal > 0) text = `${((value / shareTotal) * 100).toFixed(1)}%`;
    else if (lens === "baseline" && baselineValue !== null) {
      const diff = value - baselineValue;
      const sign = diff > 0 ? "+" : diff < 0 ? "-" : "";
      text = `${sign}${Math.abs(diff).toFixed(1)}${figure.unit === "%" ? " pp" : ""}`;
    }
    const addr = cells && cell ? ` (${cell})` : "";
    return `${text}${addr}`;
  }

  const axisUnit = lens === "share" ? "%" : lens === "baseline" && figure.unit === "%" ? "pp" : figure.unit ?? "";

  const option: ECBasicOption | null = !palette || table ? null : (() => {
    const allValues = figure.series.flatMap((item) => plotted.map((row) => transform(item.values[row])).filter((value): value is number => value !== null));
    if (lens === "actual" && baselineValue !== null) allValues.push(baselineValue);
    const scale = ticks(Math.min(0, ...allValues), Math.max(0, ...allValues));
    const low = scale[0];
    const high = scale.at(-1) ?? 1;
    const interval = scale.length > 1 ? +(scale[1] - scale[0]).toFixed(10) : undefined;
    const highlight = figure.highlight && figure.series.length === 1 && plotted.some((row) => figure.categories[row].label === figure.highlight)
      ? figure.highlight
      : null;

    return {
      animation: !reducedMotion,
      animationDuration: 320,
      textStyle: { fontFamily: palette.fontFamily, color: palette.foreground },
      grid: {
        left: 6,
        right: cells ? 92 : 60,
        top: baselineValue !== null && lens === "actual" ? 28 : 10,
        bottom: 24,
        containLabel: true,
      },
      tooltip: {
        trigger: "axis",
        confine: true,
        axisPointer: { type: "shadow" },
        backgroundColor: palette.popover,
        borderColor: palette.border,
        borderWidth: 1,
        textStyle: { color: palette.popoverForeground, fontSize: 12 },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [params];
          const first = list[0] as { dataIndex?: number } | undefined;
          const at = typeof first?.dataIndex === "number" ? plotted[first.dataIndex] : undefined;
          if (at === undefined) return "";
          const head = `<div style="font-weight:600;margin-bottom:4px">${escapeHtml(figure.categories[at].label)}</div>`;
          const lines = figure.series.map((item, sIndex) => {
            const val = item.values[at];
            const disp = val === null ? "Missing" : item.shown[at] ?? String(val);
            const extra = lens !== "actual" && val !== null ? ` (${escapeHtml(formatLabel(val, item.shown[at], null))})` : "";
            const cell = item.cells[at] ? ` · ${escapeHtml(`${figure.source.worksheet} ${item.cells[at]}`.trim())}` : "";
            const dot = `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px;background:${palette.series[sIndex % palette.series.length]}"></span>`;
            const name = figure.series.length > 1 ? `${escapeHtml(item.name)}: ` : "";
            return `<div>${dot}${name}<strong>${escapeHtml(disp)}</strong>${figure.unit && val !== null && !disp.includes(figure.unit) ? ` ${escapeHtml(figure.unit)}` : ""}${extra}<span style="opacity:.7;font-size:11px">${cell}</span></div>`;
          });
          if (baselineValue !== null && baselineLabel && baselineShown) {
            lines.push(`<div style="margin-top:4px;opacity:.75;font-size:11px">Baseline (${escapeHtml(baselineLabel)}): ${escapeHtml(baselineShown)}</div>`);
          }
          return head + lines.join("");
        },
      },
      xAxis: {
        type: "value",
        min: low,
        max: high,
        interval,
        name: axisUnit,
        nameLocation: "end",
        nameGap: 6,
        nameTextStyle: { color: palette.mutedForeground, fontSize: 11, padding: [0, 0, 0, 2] },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: palette.mutedForeground, fontSize: 11 },
        splitLine: { lineStyle: { color: palette.border, type: "dashed" } },
      },
      yAxis: {
        type: "category",
        inverse: true,
        data: plotted.map((row) => figure.categories[row].label),
        axisLine: { lineStyle: { color: palette.border } },
        axisTick: { show: false },
        axisLabel: {
          color: palette.foreground,
          fontSize: narrow ? 11 : 12,
          width: narrow ? 112 : 184,
          overflow: "break",
          lineHeight: 15,
        },
      },
      series: figure.series.map((item, sIndex) => ({
        name: item.name,
        type: "bar",
        barMaxWidth: figure.series.length > 1 ? 14 : 22,
        barGap: "20%",
        cursor: onElementSelect || onDrillDown ? "pointer" : "default",
        data: plotted.map((row) => {
          const val = transform(item.values[row]);
          const muted = highlight !== null && figure.categories[row].label !== highlight;
          const color = palette.series[sIndex % palette.series.length];
          return {
            value: val,
            itemStyle: {
              color,
              opacity: muted ? 0.34 : 1,
              borderRadius: val !== null && val < 0 ? [4, 0, 0, 4] : [0, 4, 4, 0],
            },
          };
        }),
        label: {
          show: true,
          position: "right",
          distance: 6,
          color: palette.foreground,
          fontSize: 12,
          fontWeight: 500,
          formatter: (params: unknown) => {
            const idx = (params as { dataIndex?: number }).dataIndex ?? 0;
            const row = plotted[idx];
            if (row === undefined) return "";
            return formatLabel(item.values[row], item.shown[row], item.cells[row]);
          },
        },
        ...(sIndex === 0 && lens === "actual" && baselineValue !== null && baselineLabel && baselineShown ? {
          markLine: {
            symbol: ["none", "none"],
            silent: true,
            lineStyle: { type: "dashed", color: palette.mutedForeground, width: 1.5 },
            label: {
              show: true,
              position: "end",
              formatter: `${baselineShown}`,
              color: palette.mutedForeground,
              fontSize: 11,
              fontWeight: 600,
            },
            data: [{ xAxis: baselineValue, name: baselineLabel }],
          },
        } : {}),
      })),
    };
  })();

  function toggle(row: number) {
    const next = new Set(shown);
    if (next.has(row)) next.delete(row);
    else next.add(row);
    if (next.size) change({ ...state, rows: figure.categories.map((item) => item.row).filter((item) => next.has(item)).join(",") });
  }
  function change(next: ControlState) {
    setState(next);
    void controls.write(id, next).catch(() => undefined);
  }
  function onKey(event: React.KeyboardEvent<HTMLDivElement>) {
    const last = plotted.length - 1;
    const moves: Record<string, number> = { ArrowUp: (active ?? 1) - 1, ArrowDown: (active ?? -1) + 1, Home: 0, End: last };
    if (event.key === "Escape") return setActive(null);
    if (!(event.key in moves)) return;
    event.preventDefault();
    setActive(Math.min(last, Math.max(0, moves[event.key])));
  }

  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className={cn("grid gap-3 rounded-xl border bg-card", embedded ? "p-3" : "p-4")} data-figure={id}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <FigureCaption titleId={titleId} title={figure.title} headline={figure.headline} subtitle={figure.subtitle} unit={figure.unit} source={figure.source}
          cells={figure.series.flatMap((item) => rows.map((row) => item.cells[row]))} />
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
      {!table && figure.series.length > 1 && <ul aria-label="Series" className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {figure.series.map((item, index) => <li key={item.name} className="flex items-center gap-1.5"><span aria-hidden className="size-2.5 rounded-sm" style={{ backgroundColor: `var(--chart-${index + 1})` }} />{item.name}</li>)}
      </ul>}
      {table ? <div tabIndex={0} className="overflow-x-auto"><table className="w-full text-sm">
        <caption className="sr-only">{figure.title}</caption>
        <thead><tr className="border-b bg-muted/40 text-xs text-muted-foreground"><th scope="col" className="px-2 py-1.5 text-left font-medium">{figure.category}</th>
          {figure.series.map((item) => <th key={item.name} scope="col" className="px-2 py-1.5 text-right font-medium">{item.name}</th>)}</tr></thead>
        <tbody>{rows.map((row) => <tr key={figure.categories[row].row}
          onClick={() => {
            if (onElementSelect) onElementSelect(figure.categories[row].label);
            else if (onDrillDown) setDrill({ label: figure.categories[row].label, value: figure.series[0].shown[row], cell: figure.series[0].cells[row] });
          }}
          className={cn("border-b last:border-0 hover:bg-muted/30", (onElementSelect || onDrillDown) && "cursor-pointer")}>
          <th scope="row" className="px-2 py-1.5 text-left font-normal wrap-break-word">{figure.categories[row].label}</th>
          {figure.series.map((item) => <td key={item.name} title={where(item.cells[row])} data-cell={item.cells[row] ?? undefined} className="px-2 py-1.5 text-right tabular-nums whitespace-nowrap">
            {item.values[row] === null ? <span className="text-muted-foreground">Missing</span> : item.shown[row]}<CellAddress cell={item.cells[row]} shown={cells} />
          </td>)}
        </tr>)}</tbody>
      </table></div> : <div className="grid min-w-0 gap-1">
        <EChartsCanvas
          option={option}
          height={chartHeight}
          ariaLabel={`${figure.headline || figure.title}. Arrow keys read out each category.`}
          activeIndex={active}
          onKeyDown={onKey}
          onBlur={() => setActive(null)}
          onHoverIndex={setActive}
          onElementClick={(clicked) => {
            const row = plotted[clicked.dataIndex];
            if (row === undefined) return;
            const label = figure.categories[row].label;
            if (onElementSelect) onElementSelect(label);
            else if (onDrillDown) setDrill({ label, value: figure.series[0].shown[row], cell: figure.series[0].cells[row] });
          }}
        />
        <ul className="sr-only" aria-label={figure.title}>
          {rows.map((row) => <li key={figure.categories[row].row}>
            {figure.categories[row].label}{" "}
            {figure.series.map((item) => `${item.values[row] === null ? "Missing" : item.shown[row] ?? ""}${item.cells[row] ? `, cell ${item.cells[row]}` : ""}`).join(", ")}
          </li>)}
        </ul>
        <p aria-live="polite" className="sr-only">
          {active !== null && plotted[active] !== undefined && `${figure.categories[plotted[active]].label}: ${figure.series.map((item) => `${item.name} ${item.values[plotted[active]] === null ? "missing" : item.shown[plotted[active]] ?? ""}`).join(", ")}`}
        </p>
      </div>}
      {drill && onDrillDown && <DrillDownBar target={drill} source={figure.source} onDrillDown={onDrillDown} onClear={() => setDrill(null)} />}
      {(figure.caveats.length > 0 || rows.length < figure.categories.length) && <ul className="grid gap-0.5 text-xs text-muted-foreground">
        {rows.length < figure.categories.length && <li>Shows {rows.length} of {figure.categories.length} categories.</li>}
        {figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}
      </ul>}
    </figure>
    {!embedded && <FrameControls label="Figure controls" download={{ busy: downloading, run: download, csv: () => downloadCsv(grid()) }} onAdjust={onFocus} own={<>
      <DataControls cells={cells} onCells={() => change({ ...state, cells: !cells })} grid={grid} copy={table} />
      <Button size="xs" variant="ghost" aria-pressed={sort === "largest"} onClick={() => change({ ...state, sort: sort === "largest" ? "result" : "largest" })}>
        {sort === "largest" ? <ListOrdered /> : <ArrowDownWideNarrow />} {sort === "largest" ? "Source order" : "Largest first"}
      </Button>
      <Button size="xs" variant="ghost" aria-pressed={table} onClick={() => change({ ...state, view: table ? "chart" : "table" })}>
        {table ? <ChartBar /> : <Table2 />} {table ? "Chart" : "Table"}
      </Button>
      {figure.categories.length > 1 && <DropdownMenu>
        <DropdownMenuTrigger render={<Button size="xs" variant="ghost" />}><ListFilter /> Categories</DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="max-h-80 w-max max-w-[min(20rem,90vw)] min-w-0 p-1">
          {figure.categories.map((item) => <DropdownMenuCheckboxItem key={item.row} checked={shown.has(item.row)} closeOnClick={false}
            disabled={shown.size === 1 && shown.has(item.row)} onCheckedChange={() => toggle(item.row)} className="min-h-8 pointer-coarse:min-h-10">
            <span className="wrap-anywhere">{item.label}</span>
          </DropdownMenuCheckboxItem>)}
        </DropdownMenuContent>
      </DropdownMenu>}
    </>}>
      {!inCanvas && onOpenCanvas && <Button size="icon-xs" variant="ghost" aria-label="Open in Insight Canvas" title="Open in Insight Canvas" onClick={onOpenCanvas} className="hidden lg:inline-flex"><PanelRightOpen /></Button>}
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>}
  </div>;
}
