"use client";

import { ArrowDown, ArrowUp, ArrowUpDown, ClipboardCopy, Maximize2 } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useViewState } from "@/features/chat/chat-runtime";
import { FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { figureText, type TableFigure } from "@/lib/figures";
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
  const sort = sorting(state, figure.columns.length);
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
  function toggle(column: number) {
    const next = sort?.column === column ? (sort.descending ? null : `${column}:desc`) : `${column}:asc`;
    const changed = { ...state, sort: next };
    setState(changed);
    void controls.write(id, changed).catch(() => undefined);
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(figureText({ ...figure, rows: rows.map((at) => figure.rows[at]) }));
      toast.success("The table is copied.");
    } catch {
      toast.error("The table couldn't be copied.");
    }
  }
  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className="grid gap-3 rounded-xl border bg-card p-4" data-figure={id}>
      <figcaption className="grid gap-0.5">
        <span id={titleId} className="text-sm font-semibold">{figure.title}</span>
        <span className="text-xs text-muted-foreground">Source [{figure.source.n}] · {figure.source.document}{figure.source.worksheet ? ` · ${figure.source.worksheet}` : ""}</span>
      </figcaption>
      <div tabIndex={0} className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <caption className="sr-only">{figure.title}</caption>
          <thead><tr className="border-b text-xs text-muted-foreground">
            {figure.columns.map((column, at) => {
              const active = sort?.column === at;
              const Icon = active ? (sort.descending ? ArrowDown : ArrowUp) : ArrowUpDown;
              return <th key={at} scope="col" aria-sort={active ? (sort.descending ? "descending" : "ascending") : "none"} className="py-1.5 pr-3 align-bottom font-medium">
                <button type="button" onClick={() => toggle(at)} className="inline-flex min-h-8 items-center gap-1 text-left hover:text-foreground">
                  <span className="wrap-anywhere">{column.name}</span><Icon aria-hidden className="size-3.5 shrink-0" />
                </button>
              </th>;
            })}
          </tr></thead>
          <tbody>{rows.map((at) => {
            const row = figure.rows[at];
            return <tr key={row.row} className="border-b align-top last:border-0">
              {figure.columns.map((column, index) => {
                const cell = row.cells[index] && <span className="ml-2 text-xs text-muted-foreground">{row.cells[index]}</span>;
                if (column.kind === "value") {
                  return <td key={index} className="py-1.5 pr-3 tabular-nums whitespace-nowrap">{row.values[index] === null ? "Missing" : row.text[index]}{cell}</td>;
                }
                // The first label column names the row, and later ones are ordinary cells.
                const Tag = index === heading ? "th" : "td";
                return <Tag key={index} scope={index === heading ? "row" : undefined} className="py-1.5 pr-3 font-normal wrap-anywhere">{row.text[index]}{cell}</Tag>;
              })}
            </tr>;
          })}</tbody>
        </table>
      </div>
      {figure.caveats.length > 0 && <ul className="grid gap-0.5 text-xs text-muted-foreground">{figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}</ul>}
    </figure>
    <FrameControls label="Figure controls" download={{ busy, run }} onAdjust={onFocus}
      own={<Button size="xs" variant="ghost" onClick={() => void copy()}><ClipboardCopy /> Copy table</Button>}>
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
