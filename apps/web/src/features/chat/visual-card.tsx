"use client";

import type { ActivityMessage } from "@ag-ui/core";
import type { ECBasicOption } from "echarts/types/dist/shared";
import { ArrowDown, ArrowUp, BarChart3, Filter, Maximize2, Table2 } from "lucide-react";
import { type KeyboardEvent, useEffect, useId, useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useViewState } from "@/features/chat/chat-runtime";
import { EChartsCanvas } from "@/features/chat/echarts-canvas";
import { CellAddress, DataControls, formatProvenance, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { MatrixBlockView } from "@/features/chat/matrix-figure";
import { type ChartPalette, useChartPalette, useReducedMotion } from "@/lib/echarts-theme";
import { barGrid, downloadCsv, lineGrid, tableGrid, visualGrid } from "@/lib/figure-grid";
import type { BarBlock, KpiRowBlock, LineBlock, Provenance, SourceRef, TableBlock, VisualBlock, VisualContent } from "@/lib/figures";
import { cn } from "@/lib/utils";

const MISSING = "Missing";

function formatValue(shown: string | null | undefined, unit: string | null | undefined): string {
  if (!shown) return MISSING;
  if (unit === "%" && !shown.includes("%")) return `${shown}%`;
  return shown;
}

function escapeHtml(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function provenanceBadge(provenance: Provenance, cell: string | null | undefined, source: SourceRef): string {
  if (provenance === "cells" && cell) return `cell ${cell}`;
  if (provenance === "sql") return "Verified SQL";
  if (provenance === "passage" && source.page) return `p. ${source.page}`;
  return "";
}

function blockHasCells(block: VisualBlock): boolean {
  if (block.kind === "kpi_row") return block.items.some((i) => !!i.cell);
  if (block.kind === "bar" || block.kind === "line" || block.kind === "table") return block.provenance === "cells";
  return false;
}

function blockCells(block: VisualBlock): (string | null)[] {
  if (block.kind === "bar") return block.series.flatMap((s) => s.cells);
  if (block.kind === "line") return block.lines.flatMap((l) => l.cells);
  if (block.kind === "table") return block.rows.flatMap((r) => r.cells);
  if (block.kind === "kpi_row") return block.items.map((i) => i.cell ?? null);
  return [];
}

function multiSourceLine(content: VisualContent): string {
  const byDoc = new Map<string, number[]>();
  for (const n of content.sources) {
    const name = content.documents[String(n)] ?? "";
    byDoc.set(name, [...(byDoc.get(name) ?? []), n]);
  }
  const hasSql = content.blocks.some((b) => "provenance" in b && b.provenance === "sql");
  const docs = [...byDoc].map(([name, nums]) => `${nums.map((n) => `[${n}]`).join(" ")} ${name}`.trim()).join(" · ");
  return hasSql ? `${docs} · Verified SQL` : docs;
}

function KpiRowView({ block, showCells }: { block: KpiRowBlock; showCells: boolean }) {
  const cols = block.items.length === 2 ? "sm:grid-cols-2" : block.items.length === 3 ? "sm:grid-cols-3" : "sm:grid-cols-4";
  return (
    <div data-kpi-row className={cn("grid grid-cols-2 gap-2.5", cols)}>
      {block.items.map((kpi) => (
        <div key={kpi.label} className="flex flex-col gap-1 rounded-lg border bg-muted/20 px-3 py-2.5">
          <span className="text-xs font-medium text-muted-foreground">{kpi.label}</span>
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="text-lg font-semibold tracking-tight tabular-nums">
              {formatValue(kpi.shown, kpi.unit)}
            </span>
            {kpi.delta_text && (
              <span className="whitespace-nowrap text-xs font-medium text-muted-foreground tabular-nums">
                {kpi.delta_text}{kpi.prior_label ? ` vs ${kpi.prior_label}` : ""}
              </span>
            )}
          </div>
          {(kpi.context || (showCells && kpi.cell)) && (
            <span className="text-xs text-muted-foreground">
              {kpi.context}
              {showCells && kpi.cell && <CellAddress cell={kpi.cell} shown />}
            </span>
          )}
        </div>
      ))}
    </div>
  );
}

function BarBlockView({
  block,
  palette,
  reduced,
  view,
  showCells,
  selectedRows,
}: {
  block: BarBlock;
  palette: ChartPalette | null;
  reduced: boolean;
  view: "chart" | "table";
  showCells: boolean;
  selectedRows: number[] | null;
}) {
  const [active, setActive] = useState<number | null>(null);
  const [chartWidth, setChartWidth] = useState(640);
  const visible = useMemo(() => {
    const all = block.categories.map((_, i) => i);
    if (!selectedRows) return all;
    const set = new Set(selectedRows);
    const kept = all.filter((i) => set.has(block.categories[i].row));
    return kept.length ? kept : all;
  }, [block.categories, selectedRows]);

  const baseIdx = block.baseline ? visible.find((i) => block.categories[i].label === block.baseline) ?? null : null;
  const peers = baseIdx !== null && visible.length > 1 ? visible.filter((i) => i !== baseIdx) : visible;
  const baseVal = baseIdx !== null ? block.series[0]?.values[baseIdx] ?? null : null;
  const baseShown = baseIdx !== null ? block.series[0]?.shown[baseIdx] ?? null : null;

  const narrow = chartWidth < 460;
  const maxLabelLen = Math.max(...peers.map((i) => block.categories[i].label.length), 8);
  const rawLeft = Math.max(76, Math.round(maxLabelLen * (narrow ? 6.4 : 6.8)) + 16);
  const maxLeft = narrow ? Math.max(96, Math.round(chartWidth * 0.42)) : 200;
  const leftPad = Math.min(maxLeft, rawLeft);
  const wraps = rawLeft > leftPad;
  const maxValLen = Math.max(
    ...block.series.flatMap((s) => peers.map((i) => formatValue(s.shown[i], block.unit).length)),
    4,
  );
  const rightPad = Math.min(narrow ? 62 : 84, Math.max(46, Math.round(maxValLen * 6.8) + 14));

  const option = useMemo<ECBasicOption | null>(() => {
    if (!palette || view !== "chart") return null;
    const labels = peers.map((i) => block.categories[i].label);
    const hasHighlight = !!block.highlight && peers.some((i) => block.categories[i].label === block.highlight);
    return {
      animation: !reduced,
      animationDuration: 260,
      textStyle: { fontFamily: palette.fontFamily, color: palette.foreground },
      grid: { top: baseVal !== null ? 30 : 12, right: rightPad, bottom: 26, left: leftPad },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow", shadowStyle: { color: palette.muted, opacity: 0.3 } },
        backgroundColor: palette.popover,
        borderColor: palette.border,
        borderWidth: 1,
        textStyle: { color: palette.popoverForeground, fontSize: 12, fontFamily: palette.fontFamily },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [params];
          const first = list[0] as { dataIndex?: number } | undefined;
          const peerIdx = typeof first?.dataIndex === "number" ? peers[first.dataIndex] : undefined;
          if (peerIdx === undefined) return "";
          const cat = block.categories[peerIdx].label;
          const rows = block.series.map((s, sIdx) => {
            const val = formatValue(s.shown[peerIdx], block.unit);
            const prov = provenanceBadge(block.provenance, s.cells[peerIdx], block.source);
            const dot = `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px;background:${palette.series[sIdx % palette.series.length]}"></span>`;
            const name = block.series.length > 1 ? `${escapeHtml(s.name)}: ` : "";
            const tail = prov ? ` <span style="opacity:0.65">(${escapeHtml(prov)})</span>` : "";
            return `<div>${dot}${name}<strong>${escapeHtml(val)}</strong>${tail}</div>`;
          });
          return `<div style="font-weight:600;margin-bottom:3px">${escapeHtml(cat)}</div>${rows.join("")}`;
        },
      },
      xAxis: {
        type: "value",
        name: block.unit && block.unit !== "%" ? block.unit : undefined,
        nameLocation: "end",
        nameTextStyle: { color: palette.mutedForeground, fontSize: 11 },
        splitNumber: chartWidth < 380 ? 2 : chartWidth < 500 ? 3 : 4,
        axisLabel: {
          color: palette.mutedForeground,
          fontSize: 11,
          hideOverlap: true,
          formatter: (val: number) => (block.unit === "%" ? `${val}%` : `${val}`),
        },
        splitLine: { lineStyle: { color: palette.border, type: "dashed", opacity: 0.6 } },
      },
      yAxis: {
        type: "category",
        inverse: true,
        data: labels,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: palette.foreground,
          fontSize: narrow ? 11 : 12,
          lineHeight: 14,
          width: leftPad - 12,
          overflow: wraps ? "break" : "truncate",
        },
      },
      series: block.series.map((s, sIdx) => ({
        name: s.name,
        type: "bar",
        barMaxWidth: block.series.length > 1 ? 16 : 24,
        barGap: "20%",
        itemStyle: { borderRadius: [0, 4, 4, 0], color: palette.series[sIdx % palette.series.length] },
        label: {
          show: true,
          position: "right",
          distance: 6,
          color: palette.foreground,
          fontSize: 11,
          formatter: (p: { dataIndex: number }) => formatValue(s.shown[peers[p.dataIndex]], block.unit),
        },
        data: peers.map((i) => ({
          value: s.values[i],
          itemStyle: { opacity: !hasHighlight || block.categories[i].label === block.highlight ? 1 : 0.45 },
        })),
        markLine: sIdx === 0 && baseVal !== null ? {
          silent: true,
          symbol: ["none", "none"],
          lineStyle: { color: palette.mutedForeground, type: "dashed", width: 1.5 },
          label: {
            show: true,
            position: "start",
            distance: 6,
            color: palette.mutedForeground,
            fontSize: 11,
            formatter: `${block.baseline}: ${formatValue(baseShown, block.unit)}`,
          },
          data: [{ xAxis: baseVal }],
        } : undefined,
      })),
    };
  }, [palette, view, peers, block, reduced, baseVal, baseShown, chartWidth, leftPad, rightPad, narrow, wraps]);

  function onKey(event: KeyboardEvent<HTMLDivElement>) {
    if (!peers.length) return;
    if (event.key === "ArrowDown") { event.preventDefault(); setActive((c) => c === null ? 0 : (c + 1) % peers.length); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setActive((c) => c === null ? peers.length - 1 : (c - 1 + peers.length) % peers.length); }
    else if (event.key === "Home") { event.preventDefault(); setActive(0); }
    else if (event.key === "End") { event.preventDefault(); setActive(peers.length - 1); }
    else if (event.key === "Escape") setActive(null);
  }

  if (view === "table") {
    const grid = barGrid(block, showCells, visible);
    return (
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b text-xs text-muted-foreground">
              {grid.header.map((col, idx) => (
                <th key={col} scope="col" className={cn("py-1.5 pr-3 font-medium last:pr-0", grid.numeric[idx] && "text-right")}>{col}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {grid.rows.map((row, rIdx) => (
              <tr key={visible[rIdx]} className="border-b last:border-0">
                {row.map((cell, cIdx) => (
                  <td key={`${rIdx}-${cIdx}`} className={cn("py-1.5 pr-3 last:pr-0", grid.numeric[cIdx] && "text-right tabular-nums")}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  const rowHeight = block.series.length > 1
    ? Math.max(wraps ? 46 : 38, block.series.length * 20 + 12)
    : (wraps ? 44 : 34);
  const height = Math.max(150, Math.min(540, peers.length * rowHeight + (baseVal !== null ? 58 : 40)));
  const activePeer = active !== null ? peers[active] : null;
  const readout = activePeer !== null
    ? `${block.categories[activePeer].label}: ${block.series.map((s) => `${s.name} ${formatValue(s.shown[activePeer], block.unit)}`).join(", ")}`
    : "";

  return (
    <div className="grid gap-2">
      {block.series.length > 1 && palette && (
        <ul aria-label="Series" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
          {block.series.map((s, idx) => (
            <li key={s.name} className="inline-flex items-center gap-1.5">
              <span aria-hidden className="inline-block size-2.5 shrink-0 rounded-xs" style={{ backgroundColor: palette.series[idx % palette.series.length] }} />
              <span>{s.name}</span>
            </li>
          ))}
        </ul>
      )}
      <EChartsCanvas
        option={option}
        height={height}
        ariaLabel={block.title}
        activeIndex={active}
        onKeyDown={onKey}
        onBlur={() => setActive(null)}
        onResize={(width) => setChartWidth((prev) => (prev === width ? prev : width))}
      />
      <p aria-live="polite" className="sr-only">{readout}</p>
      <ul className="sr-only" aria-label={block.title}>
        {visible.map((i) => (
          <li key={block.categories[i].row}>
            {block.categories[i].label}: {block.series.map((s) => `${s.name} ${formatValue(s.shown[i], block.unit)}`).join(", ")}
          </li>
        ))}
      </ul>
    </div>
  );
}

function LineBlockView({
  block,
  palette,
  reduced,
  view,
  showCells,
}: {
  block: LineBlock;
  palette: ChartPalette | null;
  reduced: boolean;
  view: "chart" | "table";
  showCells: boolean;
}) {
  const [active, setActive] = useState<number | null>(null);
  const option = useMemo<ECBasicOption | null>(() => {
    if (!palette || view !== "chart") return null;
    const hasHighlight = !!block.highlight && block.lines.some((l) => l.name === block.highlight);
    return {
      animation: !reduced,
      animationDuration: 280,
      textStyle: { fontFamily: palette.fontFamily, color: palette.foreground },
      grid: { top: block.unit ? 30 : 14, right: 20, bottom: 28, left: 48 },
      tooltip: {
        trigger: "axis",
        backgroundColor: palette.popover,
        borderColor: palette.border,
        borderWidth: 1,
        textStyle: { color: palette.popoverForeground, fontSize: 12, fontFamily: palette.fontFamily },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [params];
          const first = list[0] as { dataIndex?: number } | undefined;
          const pIdx = typeof first?.dataIndex === "number" ? first.dataIndex : undefined;
          if (pIdx === undefined) return "";
          const rows = block.lines.map((line, lIdx) => {
            const val = formatValue(line.shown[pIdx], block.unit);
            const prov = provenanceBadge(block.provenance, line.cells[pIdx], block.source);
            const color = line.name === block.baseline ? palette.mutedForeground : palette.series[lIdx % palette.series.length];
            const dot = `<span style="display:inline-block;width:8px;height:8px;border-radius:99px;margin-right:6px;background:${color}"></span>`;
            const tail = prov ? ` <span style="opacity:0.65">(${escapeHtml(prov)})</span>` : "";
            return `<div>${dot}${escapeHtml(line.name)}: <strong>${escapeHtml(val)}</strong>${tail}</div>`;
          });
          return `<div style="font-weight:600;margin-bottom:3px">${escapeHtml(block.periods[pIdx])}</div>${rows.join("")}`;
        },
      },
      xAxis: {
        type: "category",
        boundaryGap: false,
        data: block.periods,
        axisLine: { lineStyle: { color: palette.border } },
        axisTick: { show: false },
        axisLabel: { color: palette.mutedForeground, fontSize: 11, hideOverlap: true },
      },
      yAxis: {
        type: "value",
        name: block.unit ?? undefined,
        nameLocation: "end",
        nameTextStyle: { color: palette.mutedForeground, fontSize: 11, align: "left", padding: [0, 0, 6, 0] },
        splitNumber: 4,
        axisLabel: { color: palette.mutedForeground, fontSize: 11 },
        splitLine: { lineStyle: { color: palette.border, type: "dashed", opacity: 0.6 } },
      },
      series: block.lines.map((line, idx) => {
        const isBase = line.name === block.baseline;
        const color = isBase ? palette.mutedForeground : palette.series[idx % palette.series.length];
        const muted = hasHighlight && line.name !== block.highlight && !isBase;
        return {
          name: line.name,
          type: "line",
          smooth: false,
          connectNulls: false,
          symbol: "circle",
          symbolSize: isBase ? 5 : 6,
          data: line.values,
          itemStyle: { color, opacity: muted ? 0.4 : 1 },
          lineStyle: { color, width: line.name === block.highlight ? 2.6 : isBase ? 1.5 : 2, type: isBase ? "dashed" : "solid", opacity: muted ? 0.4 : 1 },
        };
      }),
    };
  }, [palette, view, block, reduced]);

  function onKey(event: KeyboardEvent<HTMLDivElement>) {
    const count = block.periods.length;
    if (!count) return;
    if (event.key === "ArrowRight") { event.preventDefault(); setActive((c) => c === null ? 0 : (c + 1) % count); }
    else if (event.key === "ArrowLeft") { event.preventDefault(); setActive((c) => c === null ? count - 1 : (c - 1 + count) % count); }
    else if (event.key === "Home") { event.preventDefault(); setActive(0); }
    else if (event.key === "End") { event.preventDefault(); setActive(count - 1); }
    else if (event.key === "Escape") setActive(null);
  }

  if (view === "table") {
    const grid = lineGrid(block, showCells);
    return (
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b text-xs text-muted-foreground">
              {grid.header.map((col, idx) => (
                <th key={col} scope="col" className={cn("py-1.5 pr-3 font-medium last:pr-0", grid.numeric[idx] && "text-right")}>{col}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {grid.rows.map((row, rIdx) => (
              <tr key={block.lines[rIdx]?.name ?? rIdx} className="border-b last:border-0">
                {row.map((cell, cIdx) => (
                  <td key={`${rIdx}-${cIdx}`} className={cn("py-1.5 pr-3 last:pr-0", grid.numeric[cIdx] && "text-right tabular-nums")}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  const readout = active !== null
    ? `${block.periods[active]}: ${block.lines.map((l) => `${l.name} ${formatValue(l.shown[active], block.unit)}`).join(", ")}`
    : "";

  return (
    <div className="grid gap-2">
      {palette && (
        <ul aria-label="Series" className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
          {block.lines.map((line, idx) => {
            const isBase = line.name === block.baseline;
            const color = isBase ? palette.mutedForeground : palette.series[idx % palette.series.length];
            return (
              <li key={line.name} className="inline-flex items-center gap-1.5">
                <span aria-hidden className={cn("inline-block h-0 w-3.5 shrink-0 border-t-2", isBase && "border-dashed")} style={{ borderColor: color }} />
                <span className="font-medium text-foreground">{line.name}</span>
                {line.delta_text && <span className="shrink-0 whitespace-nowrap text-muted-foreground tabular-nums">{line.delta_text}</span>}
              </li>
            );
          })}
        </ul>
      )}
      <EChartsCanvas option={option} height={240} ariaLabel={block.title} activeIndex={active} onKeyDown={onKey} onBlur={() => setActive(null)} />
      <p aria-live="polite" className="sr-only">{readout}</p>
      <ul className="sr-only" aria-label={block.title}>
        {block.lines.map((line) => (
          <li key={line.name}>
            {line.name}: {block.periods.map((p, idx) => `${p} ${formatValue(line.shown[idx], block.unit)}`).join(", ")}
          </li>
        ))}
      </ul>
    </div>
  );
}

function TableBlockView({
  block,
  showCells,
  sortCol,
  sortDir,
  onSort,
}: {
  block: TableBlock;
  showCells: boolean;
  sortCol: number | null;
  sortDir: "asc" | "desc";
  onSort: (col: number) => void;
}) {
  const order = useMemo(() => {
    const indices = block.rows.map((_, i) => i);
    if (sortCol === null) return indices;
    const isVal = block.columns[sortCol]?.kind === "value";
    return [...indices].sort((a, b) => {
      if (isVal) {
        const av = block.rows[a].values[sortCol];
        const bv = block.rows[b].values[sortCol];
        if (av === null && bv === null) return 0;
        if (av === null) return 1;
        if (bv === null) return -1;
        return sortDir === "asc" ? av - bv : bv - av;
      }
      const at = block.rows[a].text[sortCol] ?? "";
      const bt = block.rows[b].text[sortCol] ?? "";
      return sortDir === "asc" ? at.localeCompare(bt) : bt.localeCompare(at);
    });
  }, [block, sortCol, sortDir]);

  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-sm">
        <caption className="sr-only">{block.title}</caption>
        <thead>
          <tr className="border-b text-xs text-muted-foreground">
            {block.columns.map((col, idx) => {
              const sorted = sortCol === idx;
              return (
                <th key={col.name} scope="col" aria-sort={sorted ? (sortDir === "asc" ? "ascending" : "descending") : "none"}
                  className={cn("py-1.5 pr-3 font-medium last:pr-0", col.kind === "value" && "text-right")}>
                  <button type="button" onClick={() => onSort(idx)} className={cn("inline-flex items-center gap-1 hover:text-foreground", col.kind === "value" && "flex-row-reverse")}>
                    <span>{col.name}</span>
                    {sorted && (sortDir === "asc" ? <ArrowUp className="size-3" /> : <ArrowDown className="size-3" />)}
                  </button>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {order.map((rIdx) => {
            const row = block.rows[rIdx];
            return (
              <tr key={row.row} className="border-b last:border-0">
                {block.columns.map((col, cIdx) => {
                  const text = col.kind === "value" && row.values[cIdx] === null ? MISSING : (row.text[cIdx] ?? "");
                  return (
                    <td key={`${row.row}-${cIdx}`} className={cn("py-1.5 pr-3 last:pr-0", col.kind === "value" && "text-right tabular-nums")}>
                      <span>{text}</span>
                      <CellAddress cell={row.cells[cIdx]} shown={showCells} />
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** Compact, calm inline renderer for 1 to 4 server-verified visual blocks. */
export function VisualCard({
  activity,
  expanded = false,
  onFocus,
  onExpand,
}: {
  activity: ActivityMessage;
  expanded?: boolean;
  onFocus?: () => void;
  onExpand?: () => void;
}) {
  const content = activity.content as VisualContent;
  const controls = useViewState();
  const titleId = useId();
  const reduced = useReducedMotion();
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(content.title || "Visual");
  const palette = useChartPalette(captured);

  const readState = () => controls.read(activity.id);
  const [view, setView] = useState<"chart" | "table">(() => (readState().view === "table" ? "table" : "chart"));
  const [showCells, setShowCells] = useState(() => readState().cells === true);
  const [sortCol, setSortCol] = useState<number | null>(() => {
    const saved = readState().sortCol;
    return typeof saved === "number" ? saved : null;
  });
  const [sortDir, setSortDir] = useState<"asc" | "desc">(() => (readState().sortDir === "asc" ? "asc" : "desc"));
  const [selectedRows, setSelectedRows] = useState<number[] | null>(() => {
    const raw = readState().selectedRows;
    if (typeof raw !== "string") return null;
    try { const parsed = JSON.parse(raw); return Array.isArray(parsed) ? parsed.filter((n): n is number => typeof n === "number") : null; }
    catch { return null; }
  });

  useEffect(() => controls.watch(activity.id, () => {
    const saved = controls.read(activity.id);
    setView(saved.view === "table" ? "table" : "chart");
    setShowCells(saved.cells === true);
    setSortCol(typeof saved.sortCol === "number" ? saved.sortCol : null);
    setSortDir(saved.sortDir === "asc" ? "asc" : "desc");
  }), [activity.id, controls]);

  function persist(patch: Record<string, string | number | boolean | null>) {
    void controls.write(activity.id, { ...controls.read(activity.id), ...patch }).catch(() => undefined);
  }

  if (content.status !== "ready" || !content.blocks?.length) {
    return <p role="status" className="rounded-lg border px-3 py-2 text-sm text-muted-foreground">This visual is unavailable.</p>;
  }

  const single = content.blocks.length === 1 ? content.blocks[0] : null;
  const hasChart = content.blocks.some((b) => b.kind === "bar" || b.kind === "line");
  const hasCells = content.blocks.some(blockHasCells);
  const singleBar = single?.kind === "bar" ? single : null;
  const showCategoryFilter = singleBar !== null && view === "chart" && singleBar.categories.length >= 4;

  function toggleView() {
    const next = view === "chart" ? "table" : "chart";
    setView(next);
    persist({ view: next });
  }

  function toggleCells() {
    const next = !showCells;
    setShowCells(next);
    persist({ cells: next });
  }

  function handleSort(col: number) {
    const nextDir: "asc" | "desc" = sortCol === col && sortDir === "desc" ? "asc" : "desc";
    setSortCol(col);
    setSortDir(nextDir);
    persist({ sortCol: col, sortDir: nextDir });
  }

  function toggleCategory(row: number) {
    if (!singleBar) return;
    const all = singleBar.categories.map((c) => c.row);
    const current = selectedRows ?? all;
    const next = current.includes(row) ? current.filter((n) => n !== row) : [...current, row];
    if (!next.length) return;
    const normalized = next.length === all.length ? null : next;
    setSelectedRows(normalized);
    persist({ selectedRows: normalized ? JSON.stringify(normalized) : null });
  }

  const getGrid = () => {
    if (single?.kind === "table") {
      const indices = single.rows.map((_, i) => i);
      const order = sortCol === null ? indices : [...indices].sort((a, b) => {
        if (single.columns[sortCol]?.kind === "value") {
          const av = single.rows[a].values[sortCol];
          const bv = single.rows[b].values[sortCol];
          if (av === null && bv === null) return 0;
          if (av === null) return 1;
          if (bv === null) return -1;
          return sortDir === "asc" ? av - bv : bv - av;
        }
        const at = single.rows[a].text[sortCol] ?? "";
        const bt = single.rows[b].text[sortCol] ?? "";
        return sortDir === "asc" ? at.localeCompare(bt) : bt.localeCompare(at);
      });
      return tableGrid(single, showCells, order);
    }
    if (singleBar && selectedRows) {
      const set = new Set(selectedRows);
      const order = singleBar.categories.map((_, i) => i).filter((i) => set.has(singleBar.categories[i].row));
      return barGrid(singleBar, showCells, order.length ? order : undefined);
    }
    return visualGrid(content, showCells);
  };

  const singleSubtitle = [
    content.subtitle || (single && "subtitle" in single ? single.subtitle : null),
    single && "unit" in single && single.unit && !content.title.includes(single.unit) ? `Unit: ${single.unit}` : null,
  ].filter(Boolean).join(" · ");

  const footerSource = single && "source" in single && "provenance" in single
    ? formatProvenance(single.source, single.provenance, blockCells(single))
    : multiSourceLine(content);

  const kpiBlocks = content.blocks.filter((b): b is KpiRowBlock => b.kind === "kpi_row");
  const bodyBlocks = content.blocks.filter((b) => b.kind !== "kpi_row");

  const renderBlock = (block: VisualBlock, idx: number) => {
    if (block.kind === "kpi_row") return <KpiRowView key={idx} block={block} showCells={showCells} />;
    if (block.kind === "bar") return <BarBlockView key={idx} block={block} palette={palette} reduced={reduced} view={view} showCells={showCells} selectedRows={single ? selectedRows : null} />;
    if (block.kind === "line") return <LineBlockView key={idx} block={block} palette={palette} reduced={reduced} view={view} showCells={showCells} />;
    if (block.kind === "table") return <TableBlockView key={idx} block={block} showCells={showCells} sortCol={sortCol} sortDir={sortDir} onSort={handleSort} />;
    return <MatrixBlockView key={idx} block={block} />;
  };

  const inTableMode = !hasChart || view === "table";

  return (
    <div className="min-w-0">
      <figure
        ref={captured}
        aria-labelledby={titleId}
        data-figure={activity.id}
        data-figure-view={hasChart ? view : "table"}
        className="grid gap-3 rounded-xl border bg-card p-4"
      >
        <figcaption className="grid gap-0.5">
          <span id={titleId} className="text-sm font-semibold leading-snug">{content.title}</span>
          {(single ? singleSubtitle : content.subtitle) && (
            <span className="text-xs text-muted-foreground">{single ? singleSubtitle : content.subtitle}</span>
          )}
        </figcaption>

        {single ? (
          renderBlock(single, 0)
        ) : (
          <div className="grid gap-3">
            {kpiBlocks.map((block, idx) => <KpiRowView key={`kpi-${idx}`} block={block} showCells={showCells} />)}
            <div className={cn("grid grid-cols-1 gap-3", expanded && bodyBlocks.length > 1 && "lg:grid-cols-2")}>
              {bodyBlocks.map((block, idx) => {
                const fullSpan = expanded && (block.kind === "table" || block.kind === "matrix" || (bodyBlocks.length % 2 === 1 && idx === bodyBlocks.length - 1));
                const meta = ["subtitle" in block ? block.subtitle : null, "unit" in block && block.unit ? block.unit : null].filter(Boolean).join(" · ");
                return (
                  <section key={`body-${idx}`} className={cn("flex flex-col gap-2 rounded-lg border bg-background/60 p-3", fullSpan && "lg:col-span-2")}>
                    <div className="flex flex-col gap-0.5">
                      <h3 className="text-xs font-semibold text-foreground">{"title" in block ? block.title : ""}</h3>
                      {meta && <span className="text-xs text-muted-foreground">{meta}</span>}
                    </div>
                    {renderBlock(block, idx)}
                  </section>
                );
              })}
            </div>
          </div>
        )}

        {content.notes.length > 0 && (
          <ul className="grid gap-0.5 border-t pt-2 text-xs text-muted-foreground">
            {content.notes.map((note, idx) => <li key={idx}>{note.text} [{note.source}]</li>)}
          </ul>
        )}
        {content.caveats.length > 0 && (
          <ul className="grid gap-0.5 text-xs text-muted-foreground">
            {content.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}
          </ul>
        )}
        <p className="text-xs text-muted-foreground">{footerSource}</p>
      </figure>

      <FrameControls
        label="Visual controls"
        download={{ busy, run, csv: () => downloadCsv(getGrid()) }}
        onAdjust={onFocus}
        own={
          <>
            {hasChart && (
              <Button size="xs" variant="ghost" aria-pressed={view === "table"} onClick={toggleView}>
                {view === "chart" ? <><Table2 /> Table</> : <><BarChart3 /> Chart</>}
              </Button>
            )}
            {showCategoryFilter && (
              <Popover>
                <PopoverTrigger render={<Button size="xs" variant="ghost" aria-pressed={selectedRows !== null} />}>
                  <Filter /> Categories{selectedRows ? ` (${selectedRows.length}/${singleBar.categories.length})` : ""}
                </PopoverTrigger>
                <PopoverContent align="end" className="w-60 gap-2 p-3">
                  <div className="flex items-center justify-between text-xs font-medium">
                    <span>Categories</span>
                    {selectedRows && (
                      <button type="button" onClick={() => { setSelectedRows(null); persist({ selectedRows: null }); }} className="text-primary hover:underline">
                        Show all
                      </button>
                    )}
                  </div>
                  <ul className="grid max-h-56 gap-1 overflow-y-auto text-xs">
                    {singleBar.categories.map((cat) => {
                      const checked = !selectedRows || selectedRows.includes(cat.row);
                      return (
                        <li key={cat.row}>
                          <label className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 hover:bg-accent">
                            <input type="checkbox" checked={checked} onChange={() => toggleCategory(cat.row)} />
                            <span className="truncate">{cat.label}</span>
                          </label>
                        </li>
                      );
                    })}
                  </ul>
                </PopoverContent>
              </Popover>
            )}
            {inTableMode && (
              <DataControls cells={showCells} onCells={hasCells ? toggleCells : undefined} grid={getGrid} />
            )}
          </>
        }
      >
        {onExpand && (
          <Button size="icon-xs" variant="ghost" aria-label="Expand visual" title="Expand visual" onClick={onExpand}>
            <Maximize2 />
          </Button>
        )}
      </FrameControls>
    </div>
  );
}
