"use client";

import { useEffect, useRef } from "react";

import type { SheetExcerpt } from "@/lib/types";
import { cn } from "@/lib/utils";

const cellLook = "border px-2 py-1 align-top";

function Marked({ marked, children }: { marked: boolean; children: React.ReactNode }) {
  return marked ? <mark className="rounded-xs bg-mark box-decoration-clone px-0.5 text-mark-foreground">{children}</mark> : <>{children}</>;
}

/** One excerpt as a table, with a column that holds the same value in every row stated once above it. */
function Excerpt({ excerpt, at, worksheet, rows, cells }: {
  excerpt: SheetExcerpt; at: number; worksheet: string; rows: Set<string>; cells: Set<string>;
}) {
  const first = excerpt.rows[0]?.cells ?? [];
  const same = excerpt.columns.map((_, column) => excerpt.rows.length > 1 && first[column] !== ""
    && excerpt.rows.every((row) => row.cells[column] === first[column]));
  // A table needs a column left, so rows that differ in nothing shown keep every column.
  const kept = excerpt.columns.map((_, column) => column).filter((column) => !same[column] || same.every(Boolean));
  const stated = excerpt.columns.map((_, column) => column).filter((column) => !kept.includes(column));
  const marked = (row: number, column: number) => cells.has(`${at}:${row}:${column}`);
  // Rows a query read without their row numbers have no row column.
  const numbered = excerpt.rows.some((row) => row.row !== null);
  const name = (column: number) => excerpt.columns[column].header || excerpt.columns[column].letter;
  return (
    <figure className="grid min-w-0 gap-2">
      {excerpt.computed && <figcaption className="text-xs text-muted-foreground">Worked out from the rows of {worksheet}</figcaption>}
      {stated.length > 0 && <dl aria-label="Every row has" className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-sm">
        {stated.map((column) => <div key={column} className="contents">
          <dt className="text-muted-foreground">{name(column)}</dt>
          <dd className="wrap-break-word"><Marked marked={excerpt.rows.some((_, row) => marked(row, column))}>{first[column]}</Marked></dd>
        </div>)}
      </dl>}
      <div className="overflow-x-auto">
        <table className="w-max min-w-full border-collapse text-sm tabular-nums">
          <thead>
            <tr>
              {numbered && <th className={cn(cellLook, "w-px bg-muted")}><span className="sr-only">Row</span></th>}
              {kept.map((column) => (
                <th key={column} scope="col" className={cn(cellLook, "max-w-56 bg-muted text-left font-medium")}>
                  {excerpt.columns[column].letter && <span className="block text-[11px] font-normal text-muted-foreground">{excerpt.columns[column].letter}</span>}
                  {excerpt.columns[column].header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {excerpt.rows.map((row, index) => {
              const proving = rows.has(`${at}:${index}`);
              return (
                <tr key={index} data-proving={proving || undefined} className={cn(proving && "bg-mark/30")}>
                  {numbered && <th scope="row" className={cn(cellLook, "bg-muted text-right text-xs font-normal text-muted-foreground")}>{row.row}</th>}
                  {kept.map((column) => (
                    <td key={column} className={cn(cellLook, "max-w-56 wrap-break-word whitespace-pre-wrap")}>
                      <Marked marked={marked(index, column)}>{row.cells[column]}</Marked>
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {excerpt.more && <p className="text-xs text-muted-foreground">Only the first rows are shown. The original file has all of them.</p>}
    </figure>
  );
}

/** Cited worksheet rows as small sheets, with the rows that state the answer and the cells it repeats marked. */
export function SheetView({ title, worksheet, excerpts, rows, cells, waiting }: {
  title: string;
  worksheet: string;
  excerpts: SheetExcerpt[];
  /** Proving rows as "excerpt:row", and marked cells as "excerpt:row:column". */
  rows: Set<string>;
  cells: Set<string>;
  /** The proof is still being found, so the rows wait for it before they show. */
  waiting: boolean;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!waiting) scroller.current?.querySelector("[data-proving]")?.scrollIntoView({ block: "center" });
  }, [waiting, rows]);

  return (
    <div ref={scroller} role="document" aria-label={title} aria-busy={waiting} tabIndex={0}
      className="min-h-0 flex-1 overflow-auto rounded-md border bg-card outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
      <div className={cn("grid gap-5 p-3 transition-opacity duration-150 motion-reduce:transition-none", waiting && "opacity-0")}>
        {excerpts.map((excerpt, at) => <Excerpt key={at} excerpt={excerpt} at={at} worksheet={worksheet} rows={rows} cells={cells} />)}
      </div>
    </div>
  );
}
