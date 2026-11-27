"use client";

import { ArrowDown, ArrowUp, ArrowUpDown, Maximize2 } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { useViewState } from "@/features/chat/chat-runtime";
import { CellAddress, DataControls, FigureCaption, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { downloadCsv, tableGrid } from "@/lib/figure-grid";
import type { TableFigure } from "@/lib/figures";
import type { ControlState } from "@/lib/visualizations";

/** The saved sort as one of the table's columns and a direction, or the result's order. */
function sorting(state: ControlState, columns: number): { column: number; descending: boolean } | null {
  const found = typeof state.sort === "string" ? /^(\d+):(asc|desc)$/.exec(state.sort) : null;
  const column = found ? Number(found[1]) : -1;
  return found && column < columns ? { column, descending: found[2] === "desc" } : null;
}

/** A table whose values keep the workbook's displayed text and cells. */
export function TableFigureView({ id, figure, onFocus, onExpand }: { id: string; figure: TableFigure; onFocus?: () => void; onExpand?: () => void }) {
  const controls = useViewState();
  const [state, setState] = useState<ControlState>(() => controls.read(id));
  useEffect(() => controls.watch(id, () => setState({ ...controls.read(id) })), [controls, id]);
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(figure.title);
  const titleId = useId();
  const cells = state.cells === true;
  // One row has no order to choose.
  const sortable = figure.rows.length > 1;
  const sort = sortable ? sorting(state, figure.columns.length) : null;
  const rows = figure.rows.map((_, at) => at);
  if (sort) {
    const value = figure.columns[sort.column].kind === "value";
    const missing = (at: number) => value ? figure.rows[at].values[sort.column] === null : !figure.rows[at].text[sort.column];
    rows.sort((a, b) => {
      // Missing entries stay last whichever way the column sorts.
      if (missing(a) !== missing(b)) return missing(a) ? 1 : -1;
      const left = figure.rows[a], right = figure.rows[b];
      const order = value
        ? (left.values[sort.column] ?? 0) - (right.values[sort.column] ?? 0)
        : (left.text[sort.column] ?? "").localeCompare(right.text[sort.column] ?? "");
      return sort.descending ? -order : order;
    });
  }
  const heading = figure.columns.findIndex((column) => column.kind === "label");
  function change(next: ControlState) {
    setState(next);
    void controls.write(id, next).catch(() => undefined);
  }
  function toggle(column: number) {
    change({ ...state, sort: sort?.column === column ? (sort.descending ? null : `${column}:desc`) : `${column}:asc` });
  }
  const grid = () => tableGrid(figure, cells, rows);
  const where = (cell: string | null) => cell ? `${figure.source.worksheet} ${cell}`.trim() : undefined;
  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className="grid gap-3 rounded-xl border bg-card p-4" data-figure={id}>
      <FigureCaption titleId={titleId} title={figure.title} subtitle={figure.subtitle} unit={figure.unit} source={figure.source} cells={figure.rows.flatMap((row) => row.cells)} />
      <div tabIndex={0} className="overflow-x-auto">
        <table className="w-full text-sm">
          <caption className="sr-only">{figure.title}</caption>
          <thead><tr className="border-b bg-muted/40 text-xs text-muted-foreground">
            {figure.columns.map((column, at) => {
              const active = sort?.column === at;
              const Icon = active ? (sort.descending ? ArrowDown : ArrowUp) : ArrowUpDown;
              const align = column.kind === "value" ? "text-right" : "text-left";
              return <th key={at} scope="col" aria-sort={sortable ? (active ? (sort.descending ? "descending" : "ascending") : "none") : undefined} className={`px-2 py-1.5 align-bottom font-medium ${align}`}>
                {sortable
                  ? <button type="button" onClick={() => toggle(at)} className={`inline-flex min-h-8 items-center gap-1 hover:text-foreground ${column.kind === "value" ? "flex-row-reverse text-right" : "text-left"}`}>
                    <span className="wrap-break-word">{column.name}</span><Icon aria-hidden className="size-3.5 shrink-0" />
                  </button>
                  : <span className="wrap-break-word">{column.name}</span>}
              </th>;
            })}
          </tr></thead>
          <tbody>{rows.map((at) => {
            const row = figure.rows[at];
            return <tr key={row.row} className="border-b align-top last:border-0 hover:bg-muted/30">
              {figure.columns.map((column, index) => {
                const address = <CellAddress cell={row.cells[index]} shown={cells} />;
                if (column.kind === "value") {
                  return <td key={index} title={where(row.cells[index])} data-cell={row.cells[index] ?? undefined} className="px-2 py-1.5 text-right tabular-nums whitespace-nowrap">
                    {row.values[index] === null ? <span className="text-muted-foreground">Missing</span> : row.text[index]}{address}
                  </td>;
                }
                // The first label column names the row, and later ones are ordinary cells.
                const Tag = index === heading ? "th" : "td";
                return <Tag key={index} scope={index === heading ? "row" : undefined} title={where(row.cells[index])} data-cell={row.cells[index] ?? undefined} className="px-2 py-1.5 text-left font-normal wrap-break-word">{row.text[index]}{address}</Tag>;
              })}
            </tr>;
          })}</tbody>
        </table>
      </div>
      {figure.caveats.length > 0 && <ul className="grid gap-0.5 text-xs text-muted-foreground">{figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}</ul>}
    </figure>
    <FrameControls label="Figure controls" download={{ busy, run, csv: () => downloadCsv(grid()) }} onAdjust={onFocus}
      own={<DataControls cells={cells} onCells={() => change({ ...state, cells: !cells })} grid={grid} />}>
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
