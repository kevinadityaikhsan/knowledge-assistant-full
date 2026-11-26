"use client";

import { Maximize2 } from "lucide-react";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import type { MatrixCell, MatrixFigure } from "@/lib/figures";

const UNVERIFIED = "Not verified from the selected passages";

function Clause({ cell }: { cell: MatrixCell }) {
  if (!cell.clause) return <p className="text-sm text-muted-foreground italic">{UNVERIFIED}</p>;
  return <div className="grid gap-1">
    <p className="text-sm leading-snug">{cell.clause}</p>
    <p className="text-xs text-muted-foreground">
      {[cell.section, cell.heading].filter(Boolean).join(" · ")} · [{cell.source}]{cell.page ? `, p. ${cell.page}` : ""}
    </p>
  </div>;
}

/** The cited documents, each followed by the source numbers drawn from it. */
function sourceLine(figure: MatrixFigure): string {
  const byDocument = new Map<string, number[]>();
  for (const n of figure.sources) {
    const name = figure.documents[String(n)] ?? "";
    byDocument.set(name, [...(byDocument.get(name) ?? []), n]);
  }
  return [...byDocument].map(([name, numbers]) => `${numbers.map((n) => `[${n}]`).join(" ")} ${name}`.trim()).join(" · ");
}

/** A policy matrix whose cells show the passages' own sentences under their headings. */
export function MatrixFigureView({ id, figure, onFocus, onExpand }: { id: string; figure: MatrixFigure; onFocus?: () => void; onExpand?: () => void }) {
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(figure.title);
  const titleId = useId();
  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className="grid gap-3 rounded-xl border bg-card p-4" data-figure={id}>
      <figcaption className="grid gap-0.5">
        <span id={titleId} className="text-sm font-semibold">{figure.title}</span>
        <span className="text-xs text-muted-foreground">{sourceLine(figure)}</span>
      </figcaption>
      <div className="hidden sm:block">
        <table className="w-full table-fixed border-collapse text-left">
          <caption className="sr-only">{figure.title}</caption>
          <thead><tr className="border-b text-xs text-muted-foreground">
            <td className="w-[22%] py-1.5 pr-3" />
            {figure.columns.map((column) => <th key={column} scope="col" className="py-1.5 pr-3 font-medium">{column}</th>)}
          </tr></thead>
          <tbody>{figure.rows.map((row, at) => <tr key={row} className="border-b align-top last:border-0">
            <th scope="row" className="py-2 pr-3 text-sm font-medium wrap-anywhere">{row}</th>
            {figure.cells[at].map((cell, column) => <td key={figure.columns[column]} className="py-2 pr-3 wrap-anywhere"><Clause cell={cell} /></td>)}
          </tr>)}</tbody>
        </table>
      </div>
      <ul className="grid gap-3 sm:hidden" aria-label={figure.title}>
        {figure.rows.map((row, at) => <li key={row} className="grid gap-2 border-b pb-3 last:border-0 last:pb-0">
          <p className="text-sm font-medium wrap-anywhere">{row}</p>
          {figure.cells[at].map((cell, column) => <div key={figure.columns[column]} className="grid gap-1 wrap-anywhere">
            <p className="text-xs font-medium text-muted-foreground">{figure.columns[column]}</p>
            <Clause cell={cell} />
          </div>)}
        </li>)}
      </ul>
      {figure.caveats.length > 0 && <ul className="grid gap-0.5 text-xs text-muted-foreground">{figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}</ul>}
    </figure>
    <FrameControls label="Figure controls" download={{ busy, run }} onAdjust={onFocus}>
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
