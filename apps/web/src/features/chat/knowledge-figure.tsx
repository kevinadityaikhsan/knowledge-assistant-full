"use client";

import type { ActivityMessage } from "@ag-ui/core";
import { ArrowDownWideNarrow, ChartBar, ListFilter, ListOrdered, Maximize2, Table2 } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { useViewState } from "@/features/chat/chat-runtime";
import { CellAddress, DataControls, FigureCaption, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { LineFigureView } from "@/features/chat/line-figure";
import { MatrixFigureView } from "@/features/chat/matrix-figure";
import { TableFigureView } from "@/features/chat/table-figure";
import { barGrid, downloadCsv, ticks } from "@/lib/figure-grid";
import type { BarFigure, FigureContent } from "@/lib/figures";
import type { ControlState } from "@/lib/visualizations";

export function KnowledgeFigure({ activity, onFocus, onExpand }: { activity: ActivityMessage; onFocus?: () => void; onExpand?: () => void }) {
  const content = activity.content as FigureContent;
  if (content.status === "pending") {
    return <div role="status" className="h-56 animate-pulse rounded-xl border bg-muted/40 p-4 text-sm text-muted-foreground motion-reduce:animate-none">Drawing the figure…</div>;
  }
  if (content.status === "refused") return <p role="status" className="rounded-lg border px-3 py-2 text-sm text-muted-foreground">{content.note}</p>;
  if (content.kind === "line") return <LineFigureView id={activity.id} figure={content} onFocus={onFocus} onExpand={onExpand} />;
  if (content.kind === "table") return <TableFigureView id={activity.id} figure={content} onFocus={onFocus} onExpand={onExpand} />;
  if (content.kind === "matrix") return <MatrixFigureView id={activity.id} figure={content} onFocus={onFocus} onExpand={onExpand} />;
  return <ReadyFigure id={activity.id} figure={content} onFocus={onFocus} onExpand={onExpand} />;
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
  return rows.sort((a, b) => (values[b] ?? -Infinity) - (values[a] ?? -Infinity));
}

function ReadyFigure({ id, figure, onFocus, onExpand }: { id: string; figure: BarFigure; onFocus?: () => void; onExpand?: () => void }) {
  const controls = useViewState();
  const [state, setState] = useState<ControlState>(() => controls.read(id));
  const { captured, busy: downloading, run: download } = useSnapshotDownload<HTMLElement>(figure.title);
  const titleId = useId();
  useEffect(() => controls.watch(id, () => setState({ ...controls.read(id) })), [controls, id]);
  const sort = typeof state.sort === "string" ? state.sort : figure.order === null ? "result" : "largest";
  const table = state.view === "table";
  const cells = state.cells === true;
  const shown = shownRows(figure, state);
  const rows = ordered(figure, sort, shown);
  const grid = () => barGrid(figure, cells, rows);
  const where = (cell: string | null) => cell ? `${figure.source.worksheet} ${cell}`.trim() : undefined;
  const values = figure.series.flatMap((item) => rows.map((row) => item.values[row]).filter((value): value is number => value !== null));
  const scale = ticks(Math.min(0, ...values), Math.max(0, ...values));
  const low = scale[0];
  const span = (scale.at(-1) ?? 1) - low || 1;
  const zero = (-low / span) * 100;
  // Mirrors the widest value label so the scale ticks align with the bar track above them.
  const widest = rows.flatMap((row) => figure.series.map((item) => item.values[row] === null
    ? "Missing" : `${item.shown[row] ?? ""}${cells && item.cells[row] ? ` ${item.cells[row]}` : ""}`))
    .reduce((best, text) => text.length > best.length ? text : best, "");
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
  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className="grid gap-3 rounded-xl border bg-card p-4" data-figure={id}>
      <FigureCaption titleId={titleId} title={figure.title} subtitle={figure.subtitle} source={figure.source}
        cells={figure.series.flatMap((item) => rows.map((row) => item.cells[row]))} />
      {!table && figure.series.length > 1 && <ul aria-label="Series" className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {figure.series.map((item, index) => <li key={item.name} className="flex items-center gap-1.5"><span aria-hidden className="size-2.5 rounded-sm" style={{ backgroundColor: `var(--chart-${index + 1})` }} />{item.name}</li>)}
      </ul>}
      {table ? <div tabIndex={0} className="overflow-x-auto"><table className="w-full text-sm">
        <caption className="sr-only">{figure.title}</caption>
        <thead><tr className="border-b bg-muted/40 text-xs text-muted-foreground"><th scope="col" className="px-2 py-1.5 text-left font-medium">{figure.category}</th>
          {figure.series.map((item) => <th key={item.name} scope="col" className="px-2 py-1.5 text-right font-medium">{item.name}</th>)}</tr></thead>
        <tbody>{rows.map((row) => <tr key={figure.categories[row].row} className="border-b last:border-0 hover:bg-muted/30">
          <th scope="row" className="px-2 py-1.5 text-left font-normal wrap-break-word">{figure.categories[row].label}</th>
          {figure.series.map((item) => <td key={item.name} title={where(item.cells[row])} data-cell={item.cells[row] ?? undefined} className="px-2 py-1.5 text-right tabular-nums whitespace-nowrap">
            {item.values[row] === null ? <span className="text-muted-foreground">Missing</span> : item.shown[row]}<CellAddress cell={item.cells[row]} shown={cells} />
          </td>)}
        </tr>)}</tbody>
      </table></div> : <div className="grid gap-1.5"><ul className="grid gap-2.5" aria-label={figure.title}>
        {rows.map((row) => <li key={figure.categories[row].row} className="grid gap-1 sm:grid-cols-[minmax(7rem,13rem)_1fr] sm:items-center sm:gap-3">
          <span className="text-sm leading-snug wrap-anywhere">{figure.categories[row].label}</span>
          <span className="grid gap-1">{figure.series.map((item, index) => {
            const value = item.values[row];
            const width = value === null ? 0 : (Math.abs(value) / span) * 100;
            const start = value !== null && value < 0 ? zero - width : zero;
            return <span key={item.name} className="grid grid-cols-[1fr_auto] items-center gap-2" title={where(item.cells[row])} data-cell={item.cells[row] ?? undefined}>
              <span aria-hidden className="relative h-4 rounded-sm bg-muted">
                {scale.slice(1, -1).map((tick) => <span key={tick} className="absolute inset-y-0 w-px bg-border/60" style={{ left: `${((tick - low) / span) * 100}%` }} />)}
                <span className="absolute inset-y-0 w-px bg-border" style={{ left: `${zero}%` }} />
                {value !== null && <span className="absolute inset-y-0 rounded-sm" style={{ left: `${start}%`, width: `${width}%`, backgroundColor: `var(--chart-${index + 1})` }} />}
              </span>
              <span className="min-w-12 text-right text-sm tabular-nums">{value === null ? <span className="text-muted-foreground">Missing</span> : item.shown[row]}
                {figure.series.length > 1 && <span className="sr-only"> {item.name}</span>}
                <CellAddress cell={item.cells[row]} shown={cells} /></span>
            </span>;
          })}</span>
        </li>)}
      </ul>
      <div aria-hidden data-axis className="grid gap-1 sm:grid-cols-[minmax(7rem,13rem)_1fr] sm:gap-3">
        <span className="hidden sm:block" />
        <div className="grid grid-cols-[1fr_auto] items-center gap-2">
          <div className="relative h-4 text-[11px] text-muted-foreground tabular-nums">
            {scale.map((tick, index) => <span key={tick}
              className={`absolute top-0 ${index === 0 ? "" : index === scale.length - 1 ? "-translate-x-full" : "-translate-x-1/2"}`}
              style={{ left: `${((tick - low) / span) * 100}%` }}>{tick}</span>)}
          </div>
          <span className="invisible min-w-12 text-right text-sm tabular-nums">{widest}</span>
        </div>
      </div></div>}
      {(figure.caveats.length > 0 || rows.length < figure.categories.length) && <ul className="grid gap-0.5 text-xs text-muted-foreground">
        {rows.length < figure.categories.length && <li>Shows {rows.length} of {figure.categories.length} categories.</li>}
        {figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}
      </ul>}
    </figure>
    <FrameControls label="Figure controls" download={{ busy: downloading, run: download, csv: () => downloadCsv(grid()) }} onAdjust={onFocus} own={<>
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
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
