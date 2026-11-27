"use client";

import { ArrowDown, ArrowUp, ArrowUpDown, Maximize2, PanelRightOpen } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { useViewState } from "@/features/chat/chat-runtime";
import { DrillDownBar, type DrillTarget } from "@/features/chat/drill-down-bar";
import { CellAddress, DataControls, FigureCaption, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { downloadCsv, tableGrid } from "@/lib/figure-grid";
import type { TableFigure } from "@/lib/figures";
import { cn } from "@/lib/utils";
import type { ControlState } from "@/lib/visualizations";

type Sort = { column: number; direction: "asc" | "desc" } | null;

function readSort(value: unknown, columns: number): Sort {
  if (typeof value !== "string") return null;
  const [raw, direction] = value.split(":");
  const column = Number(raw);
  if (!raw || !Number.isInteger(column) || column < 0 || column >= columns || (direction !== "asc" && direction !== "desc")) return null;
  return { column, direction };
}

function ordered(figure: TableFigure, sort: Sort): number[] {
  const rows = figure.rows.map((_, at) => at);
  if (!sort) return rows;
  const { column, direction } = sort;
  const sign = direction === "asc" ? 1 : -1;
  const numeric = figure.columns[column].kind === "value";
  return [...rows].sort((a, b) => {
    const left = numeric ? figure.rows[a].values[column] : figure.rows[a].text[column];
    const right = numeric ? figure.rows[b].values[column] : figure.rows[b].text[column];
    if (left === null && right === null) return 0;
    if (left === null) return 1;
    if (right === null) return -1;
    return sign * (numeric ? Number(left) - Number(right) : String(left).localeCompare(String(right)));
  });
}

/** A sortable native table whose rows carry each value's displayed text and cell. */
export function TableFigureView({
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
  figure: TableFigure;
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
  const [drill, setDrill] = useState<DrillTarget | null>(null);
  useEffect(() => controls.watch(id, () => setState({ ...controls.read(id) })), [controls, id]);
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(figure.title);
  const titleId = useId();
  const sortable = figure.rows.length > 1;
  const sort = sortable ? readSort(state.sort, figure.columns.length) : null;
  const cells = state.cells === true;
  const order = ordered(figure, sort);
  const where = (cell: string | null) => cell ? `${figure.source.worksheet} ${cell}`.trim() : undefined;
  const labelColumn = figure.columns.findIndex((c) => c.kind === "label");
  const valueColumn = figure.columns.findIndex((c) => c.kind === "value");
  function change(next: ControlState) {
    setState(next);
    void controls.write(id, next).catch(() => undefined);
  }
  function sortBy(column: number) {
    const next = sort?.column !== column ? `${column}:asc` : sort.direction === "asc" ? `${column}:desc` : "";
    change({ ...state, sort: next });
  }
  const grid = () => tableGrid(figure, cells, order);
  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className={cn("grid gap-3 rounded-xl border bg-card", embedded ? "p-3" : "p-4")} data-figure={id}>
      <FigureCaption titleId={titleId} title={figure.title} subtitle={figure.subtitle} unit={figure.unit} source={figure.source} cells={figure.rows.flatMap((row) => row.cells)} />
      <div tabIndex={0} className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">{figure.title}</caption>
          <thead><tr className="border-b bg-muted/40 text-xs text-muted-foreground">
            {figure.columns.map((column, at) => {
              const active = sort?.column === at;
              const numeric = column.kind === "value";
              return <th key={at} scope="col" aria-sort={!sortable ? undefined : active ? (sort.direction === "asc" ? "ascending" : "descending") : "none"}
                className={cn("px-2 py-1.5 font-medium", numeric ? "text-right" : "text-left")}>
                {sortable ? <button type="button" onClick={() => sortBy(at)}
                  className={cn("inline-flex items-center gap-1 hover:text-foreground", numeric && "ml-auto flex-row-reverse")}>
                  {column.name}
                  {active ? (sort.direction === "asc" ? <ArrowUp aria-hidden className="size-3 shrink-0" /> : <ArrowDown aria-hidden className="size-3 shrink-0" />)
                    : <ArrowUpDown aria-hidden className="size-3 shrink-0 opacity-50" />}
                </button> : column.name}
              </th>;
            })}
          </tr></thead>
          <tbody>{order.map((at) => {
            const row = figure.rows[at];
            const rowLabel = labelColumn >= 0 ? row.text[labelColumn] : null;
            return <tr key={row.row}
              onClick={() => {
                if (!rowLabel) return;
                if (onElementSelect) onElementSelect(rowLabel);
                else if (onDrillDown) {
                  setDrill({
                    label: rowLabel,
                    value: valueColumn >= 0 ? row.text[valueColumn] : null,
                    cell: valueColumn >= 0 ? row.cells[valueColumn] : row.cells[labelColumn],
                  });
                }
              }}
              className={cn("border-b last:border-0 hover:bg-muted/30", (onElementSelect || onDrillDown) && rowLabel && "cursor-pointer")}>
              {figure.columns.map((column, index) => {
                const missing = column.kind === "value" && row.values[index] === null;
                const cell = <>{missing ? <span className="text-muted-foreground">Missing</span> : row.text[index] ?? ""}<CellAddress cell={row.cells[index]} shown={cells} /></>;
                return index === labelColumn
                  ? <th key={index} scope="row" title={where(row.cells[index])} data-cell={row.cells[index] ?? undefined} className="px-2 py-1.5 text-left font-normal wrap-break-word">{cell}</th>
                  : <td key={index} title={where(row.cells[index])} data-cell={row.cells[index] ?? undefined}
                    className={column.kind === "value" ? "px-2 py-1.5 text-right tabular-nums whitespace-nowrap" : "px-2 py-1.5 text-left wrap-break-word"}>{cell}</td>;
              })}
            </tr>;
          })}</tbody>
        </table>
      </div>
      {drill && onDrillDown && <DrillDownBar target={drill} source={figure.source} onDrillDown={onDrillDown} onClear={() => setDrill(null)} />}
      {figure.caveats.length > 0 && <ul className="grid gap-0.5 text-xs text-muted-foreground">{figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}</ul>}
    </figure>
    {!embedded && <FrameControls label="Figure controls" download={{ busy, run, csv: () => downloadCsv(grid()) }} onAdjust={onFocus}
      own={<DataControls cells={cells} onCells={() => change({ ...state, cells: !cells })} grid={grid} />}>
      {!inCanvas && onOpenCanvas && <Button size="icon-xs" variant="ghost" aria-label="Open in Insight Canvas" title="Open in Insight Canvas" onClick={onOpenCanvas} className="hidden lg:inline-flex"><PanelRightOpen /></Button>}
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>}
  </div>;
}
