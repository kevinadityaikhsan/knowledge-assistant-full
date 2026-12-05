"use client";

import { useEffect, useRef } from "react";

import type { SheetExcerpt } from "@/lib/types";
import { cn } from "@/lib/utils";

const cellLook = "border px-2 py-1 align-top";

/** Cited worksheet rows as a small sheet, with the rows that state the answer and the cells it repeats marked. */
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
        {excerpts.map((excerpt, sheet) => (
          <figure key={sheet} className="grid min-w-0 gap-1.5">
            {excerpt.computed && <figcaption className="text-xs text-muted-foreground">Worked out from the rows of {worksheet}</figcaption>}
            <div className="overflow-x-auto">
              <table className="w-max min-w-full border-collapse text-sm tabular-nums">
                <thead>
                  <tr>
                    {!excerpt.computed && <th className={cn(cellLook, "w-px bg-muted")}><span className="sr-only">Row</span></th>}
                    {excerpt.columns.map((column, index) => (
                      <th key={index} scope="col" className={cn(cellLook, "max-w-56 bg-muted text-left font-medium")}>
                        {column.letter && <span className="block text-[11px] font-normal text-muted-foreground">{column.letter}</span>}
                        {column.header}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {excerpt.rows.map((row, index) => {
                    const proving = rows.has(`${sheet}:${index}`);
                    return (
                      <tr key={index} data-proving={proving || undefined} className={cn(proving && "bg-mark/30")}>
                        {!excerpt.computed && <th scope="row" className={cn(cellLook, "bg-muted text-right text-xs font-normal text-muted-foreground")}>{row.row}</th>}
                        {row.cells.map((cell, column) => (
                          <td key={column} className={cn(cellLook, "max-w-56 wrap-break-word whitespace-pre-wrap")}>
                            {cells.has(`${sheet}:${index}:${column}`)
                              ? <mark className="rounded-xs bg-mark box-decoration-clone px-0.5 text-mark-foreground">{cell}</mark> : cell}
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
        ))}
      </div>
    </div>
  );
}
