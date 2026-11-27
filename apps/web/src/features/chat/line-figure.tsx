"use client";

import { ChartLine, Maximize2, Table2 } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useViewState } from "@/features/chat/chat-runtime";
import { FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import type { LineFigure } from "@/lib/figures";
import type { ControlState } from "@/lib/visualizations";

const HEIGHT = 220;
const PAD = { right: 12, top: 12, bottom: 28 };
// The width one axis label needs per character, and the room a period label needs apart.
const CHAR = 7;
const LABEL_GAP = 52;

/** The period's own label, the last part of a header such as "Six half terms / 2018/19". */
function periodLabel(header: string): string {
  return header.split(" / ").at(-1) ?? header;
}

/** Runs of consecutive points with values, so a missing period leaves a gap in the line. */
function segments(values: (number | null)[]): [number, number][][] {
  const runs: [number, number][][] = [];
  values.forEach((value, at) => {
    if (value === null) return;
    const previous = runs.at(-1);
    if (previous && previous.at(-1)?.[0] === at - 1) previous.push([at, value]);
    else runs.push([[at, value]]);
  });
  return runs;
}

/** Four round steps from the lower to the upper bound of the values. */
function ticks(low: number, high: number): number[] {
  const raw = (high - low) / 4 || 1;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((value) => value >= raw) ?? raw;
  const start = Math.floor(low / step) * step;
  return Array.from({ length: Math.ceil((high - start) / step) + 1 }, (_, n) => +(start + n * step).toFixed(10));
}

/** A line figure whose points carry the workbook's displayed text and cells. */
export function LineFigureView({ id, figure, onFocus, onExpand }: { id: string; figure: LineFigure; onFocus?: () => void; onExpand?: () => void }) {
  const controls = useViewState();
  const [state, setState] = useState<ControlState>(() => controls.read(id));
  useEffect(() => controls.watch(id, () => setState({ ...controls.read(id) })), [controls, id]);
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(figure.title);
  const plot = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const titleId = useId();
  const table = state.view === "table";
  // The chart's container mounts again after the table view, so it is measured anew each time.
  useEffect(() => {
    const node = plot.current;
    if (!node) return;
    setWidth(Math.floor(node.clientWidth));
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(node);
    return () => observer.disconnect();
  }, [table]);
  const values = figure.lines.flatMap((item) => item.values.filter((value): value is number => value !== null));
  const scale = ticks(Math.min(0, ...values), Math.max(0, ...values));
  const low = scale[0], high = scale.at(-1) ?? 1;
  const left = Math.max(...scale.map((tick) => String(tick).length)) * CHAR + 12;
  const x = (at: number) => left + (at * (width - left - PAD.right)) / Math.max(1, figure.periods.length - 1);
  // Crowded periods show every step-th label, always with the first and the last.
  const step = Math.max(1, Math.ceil((figure.periods.length * LABEL_GAP) / Math.max(1, width - left - PAD.right)));
  const last = figure.periods.length - 1;
  const labelled = (at: number) => at === last || (at % step === 0 && last - at >= step);
  const anchor = (at: number) => (at === 0 ? "start" : at === figure.periods.length - 1 ? "end" : "middle");
  const y = (value: number) => PAD.top + ((high - value) * (HEIGHT - PAD.top - PAD.bottom)) / (high - low || 1);
  function change(next: ControlState) {
    setState(next);
    void controls.write(id, next).catch(() => undefined);
  }
  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className="grid gap-3 rounded-xl border bg-card p-4" data-figure={id}>
      <figcaption className="grid gap-0.5">
        <span id={titleId} className="text-sm font-semibold">{figure.title}</span>
        <span className="text-xs text-muted-foreground">Source [{figure.source.n}] · {figure.source.document}{figure.source.worksheet ? ` · ${figure.source.worksheet}` : ""}</span>
      </figcaption>
      {table ? <div tabIndex={0} className="overflow-x-auto"><table className="w-full text-left text-sm">
        <caption className="sr-only">{figure.title}</caption>
        <thead><tr className="border-b text-xs text-muted-foreground"><th scope="col" className="py-1.5 pr-3 font-medium">{figure.category}</th>
          {figure.periods.map((period, at) => <th key={at} scope="col" className="py-1.5 pr-3 font-medium">{periodLabel(period)}</th>)}</tr></thead>
        <tbody>{figure.lines.map((item) => <tr key={item.row} className="border-b last:border-0">
          <th scope="row" className="py-1.5 pr-3 font-normal">{item.name}</th>
          {item.values.map((value, at) => <td key={at} className="py-1.5 pr-3 tabular-nums">{value === null ? "Missing" : item.shown[at]}
            {item.cells[at] && <span className="ml-2 text-xs text-muted-foreground">{item.cells[at]}</span>}</td>)}
        </tr>)}</tbody>
      </table></div> : <div ref={plot} className="min-w-0">
        {width > 0 && <svg role="img" aria-label={figure.title} width={width} height={HEIGHT} className="block overflow-visible">
          {scale.map((tick) => <g key={tick}>
            <line x1={left} x2={width - PAD.right} y1={y(tick)} y2={y(tick)} className="stroke-border" strokeWidth={tick === 0 ? 1.5 : 1} />
            <text x={left - 6} y={y(tick)} dy="0.32em" textAnchor="end" className="fill-muted-foreground text-[11px] tabular-nums">{tick}</text>
          </g>)}
          {figure.periods.map((period, at) => labelled(at) && <text key={at} x={x(at)} y={HEIGHT - 8} textAnchor={anchor(at)} className="fill-muted-foreground text-[11px]">{periodLabel(period)}</text>)}
          {figure.lines.map((item, index) => <g key={item.row} style={{ color: `var(--chart-${index + 1})` }}>
            {segments(item.values).map((run) => <polyline key={run[0][0]} fill="none" stroke="currentColor" strokeWidth={2}
              points={run.map(([at, value]) => `${x(at)},${y(value)}`).join(" ")} />)}
            {item.values.map((value, at) => value === null ? null : <circle key={at} cx={x(at)} cy={y(value)} r={3.5} fill="currentColor">
              <title>{`${item.name}, ${periodLabel(figure.periods[at])}: ${item.shown[at]}${item.cells[at] ? `, cell ${item.cells[at]}` : ""}`}</title>
            </circle>)}
          </g>)}
        </svg>}
      </div>}
      <ul aria-label="Lines" className="grid gap-1 text-xs sm:grid-cols-2">
        {figure.lines.map((item, index) => {
          const last = item.values.findLastIndex((value) => value !== null);
          return <li key={item.row} className="flex min-w-0 items-center gap-1.5">
            <span aria-hidden className="size-2.5 shrink-0 rounded-sm" style={{ backgroundColor: `var(--chart-${index + 1})` }} />
            <span className="min-w-0 truncate">{item.name}</span>
            {last >= 0 && <span className="shrink-0 tabular-nums text-muted-foreground">{periodLabel(figure.periods[last])}: {item.shown[last]} · {item.cells[last]}</span>}
          </li>;
        })}
      </ul>
      {figure.caveats.length > 0 && <ul className="grid gap-0.5 text-xs text-muted-foreground">{figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}</ul>}
    </figure>
    <FrameControls label="Figure controls" download={{ busy, run }} onAdjust={onFocus} own={
      <Button size="xs" variant="ghost" aria-pressed={table} onClick={() => change({ ...state, view: table ? "chart" : "table" })}>
        {table ? <ChartLine /> : <Table2 />} {table ? "Chart" : "Table"}
      </Button>}>
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
