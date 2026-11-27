"use client";

import { ChartLine, Maximize2, Table2 } from "lucide-react";
import { type KeyboardEvent, type PointerEvent, useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useViewState } from "@/features/chat/chat-runtime";
import { CellAddress, DataControls, FigureCaption, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { downloadCsv, lineGrid, ticks } from "@/lib/figure-grid";
import type { LineFigure } from "@/lib/figures";
import type { ControlState } from "@/lib/visualizations";

const HEIGHT = 220;
const PAD = { right: 12, top: 12, bottom: 28 };
// The width one axis label needs per character, and the least room a period label needs apart.
const CHAR = 7;
const LABEL_GAP = 52;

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

/** A line figure whose points carry the workbook's displayed text and cells. */
export function LineFigureView({ id, figure, onFocus, onExpand }: { id: string; figure: LineFigure; onFocus?: () => void; onExpand?: () => void }) {
  const controls = useViewState();
  const [state, setState] = useState<ControlState>(() => controls.read(id));
  useEffect(() => controls.watch(id, () => setState({ ...controls.read(id) })), [controls, id]);
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(figure.title);
  const plot = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [active, setActive] = useState<number | null>(null);
  const titleId = useId();
  const table = state.view === "table";
  const cells = state.cells === true;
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
  const last = figure.periods.length - 1;
  const x = (at: number) => left + (at * (width - left - PAD.right)) / Math.max(1, last);
  // Crowded periods show every step-th label, always with the first and the last.
  const gap = Math.max(LABEL_GAP, Math.max(...figure.periods.map((period) => period.length)) * CHAR + 12);
  const step = Math.max(1, Math.ceil((figure.periods.length * gap) / Math.max(1, width - left - PAD.right)));
  const labelled = (at: number) => at === last || (at % step === 0 && last - at >= step);
  const anchor = (at: number) => (at === 0 ? "start" : at === last ? "end" : "middle");
  const y = (value: number) => PAD.top + ((high - value) * (HEIGHT - PAD.top - PAD.bottom)) / (high - low || 1);
  function change(next: ControlState) {
    setState(next);
    void controls.write(id, next).catch(() => undefined);
  }
  function point(event: PointerEvent<SVGSVGElement>) {
    const offset = event.clientX - event.currentTarget.getBoundingClientRect().left;
    setActive(Math.min(last, Math.max(0, Math.round(((offset - left) * last) / Math.max(1, width - left - PAD.right)))));
  }
  function key(event: KeyboardEvent<SVGSVGElement>) {
    const moves: Record<string, number> = { ArrowLeft: (active ?? 1) - 1, ArrowRight: (active ?? -1) + 1, Home: 0, End: last };
    if (event.key === "Escape") return setActive(null);
    if (!(event.key in moves)) return;
    event.preventDefault();
    setActive(Math.min(last, Math.max(0, moves[event.key])));
  }
  const grid = () => lineGrid(figure, cells);
  const where = (cell: string | null) => cell ? `${figure.source.worksheet} ${cell}`.trim() : undefined;
  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className="grid gap-3 rounded-xl border bg-card p-4" data-figure={id}>
      <FigureCaption titleId={titleId} title={figure.title} subtitle={figure.subtitle} source={figure.source} cells={figure.lines.flatMap((item) => item.cells)} />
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
        {width > 0 && <svg role="img" aria-label={`${figure.title}. Arrow keys read out each period.`} tabIndex={0} width={width} height={HEIGHT}
          className="block overflow-visible rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
          onPointerMove={point} onPointerLeave={() => setActive(null)} onKeyDown={key} onBlur={() => setActive(null)}>
          {scale.map((tick) => <g key={tick}>
            <line x1={left} x2={width - PAD.right} y1={y(tick)} y2={y(tick)} className="stroke-border" strokeWidth={tick === 0 ? 1.5 : 1} />
            <text x={left - 6} y={y(tick)} dy="0.32em" textAnchor="end" className="fill-muted-foreground text-[11px] tabular-nums">{tick}</text>
          </g>)}
          {figure.periods.map((period, at) => labelled(at) && <text key={at} x={x(at)} y={HEIGHT - 8} textAnchor={anchor(at)} className="fill-muted-foreground text-[11px]">{period}</text>)}
          {active !== null && <line x1={x(active)} x2={x(active)} y1={PAD.top} y2={HEIGHT - PAD.bottom} className="stroke-muted-foreground" strokeDasharray="3 3" />}
          {figure.lines.map((item, index) => <g key={item.row} style={{ color: `var(--chart-${index + 1})` }}>
            {segments(item.values).map((run) => <polyline key={run[0][0]} fill="none" stroke="currentColor" strokeWidth={2}
              points={run.map(([at, value]) => `${x(at)},${y(value)}`).join(" ")} />)}
            {item.values.map((value, at) => value === null ? null : <circle key={at} cx={x(at)} cy={y(value)} r={at === active ? 5 : 3.5} fill="currentColor" data-cell={item.cells[at] ?? undefined} />)}
          </g>)}
        </svg>}
        <p aria-live="polite" className="min-h-4 text-xs text-muted-foreground tabular-nums">
          {active !== null && <><span className="font-medium text-foreground">{figure.periods[active]}</span>{figure.lines.map((item) =>
            <span key={item.row}> · {item.name} {item.values[active] === null ? "missing" : item.shown[active]}{cells && item.cells[active] ? ` (${item.cells[active]})` : ""}</span>)}</>}
        </p>
      </div>}
      {!table && <ul aria-label="Lines" className="grid gap-x-6 gap-y-1.5 text-xs sm:grid-cols-2">
        {figure.lines.map((item, index) => {
          const latest = item.values.findLastIndex((value) => value !== null);
          return <li key={item.row} className="flex min-w-0 items-baseline gap-1.5">
            <span aria-hidden className="size-2.5 shrink-0 translate-y-px rounded-sm" style={{ backgroundColor: `var(--chart-${index + 1})` }} />
            <span className="min-w-0">{item.name}</span>
            {latest >= 0 && <span className="ml-auto shrink-0 pl-2 font-medium tabular-nums" title={where(item.cells[latest])}>
              {latest < last && <span className="font-normal text-muted-foreground">{figure.periods[latest]} </span>}{item.shown[latest]}<CellAddress cell={item.cells[latest]} shown={cells} />
            </span>}
          </li>;
        })}
      </ul>}
      {figure.caveats.length > 0 && <ul className="grid gap-0.5 text-xs text-muted-foreground">{figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}</ul>}
    </figure>
    <FrameControls label="Figure controls" download={{ busy, run, csv: () => downloadCsv(grid()) }} onAdjust={onFocus} own={<>
      <DataControls cells={cells} onCells={() => change({ ...state, cells: !cells })} grid={grid} copy={table} />
      <Button size="xs" variant="ghost" aria-pressed={table} onClick={() => change({ ...state, view: table ? "chart" : "table" })}>
        {table ? <ChartLine /> : <Table2 />} {table ? "Chart" : "Table"}
      </Button></>}>
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
