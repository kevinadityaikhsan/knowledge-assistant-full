"use client";

import { Maximize2 } from "lucide-react";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { DataControls, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { downloadCsv, matrixGrid } from "@/lib/figure-grid";
import type { MatrixCell, MatrixFigure, MatrixPoint } from "@/lib/figures";

const UNVERIFIED = "Not verified from the selected passages";

const joinPlace = (parts: (string | null | undefined)[], point: MatrixPoint) =>
  [...parts.filter(Boolean), `[${point.source}]${point.page ? `, p. ${point.page}` : ""}`].join(" · ");

const fullPlace = (point: MatrixPoint) => joinPlace([point.section, point.heading], point);

const shownPlace = (point: MatrixPoint, labels: string[]) => {
  const same = point.section && labels.some((label) => label.trim().toLowerCase() === point.section!.trim().toLowerCase());
  return joinPlace([same ? null : point.section, point.heading], point);
};

/** A cell's verified points, its source stated once when every point shares it. */
function Clause({ cell, labels }: { cell: MatrixCell; labels: string[] }) {
  if (!cell.points.length) return <p className="text-sm text-muted-foreground italic">{UNVERIFIED}</p>;
  const full = new Set(cell.points.map(fullPlace));
  const shared = full.size === 1 ? shownPlace(cell.points[0], labels) : null;
  const sharedFull = full.size === 1 ? [...full][0] : undefined;
  return <div className="grid gap-1">
    {cell.points.length === 1
      ? <p className="text-sm leading-snug">{cell.points[0].text}</p>
      : <ul className="grid list-disc gap-1 pl-4 text-sm leading-snug marker:text-muted-foreground">
        {cell.points.map((point) => <li key={`${point.source}:${point.text}`}>
          {point.text}
          {!shared && <span title={fullPlace(point)} className="block text-xs text-muted-foreground">{shownPlace(point, labels)}</span>}
        </li>)}
      </ul>}
    {shared && <p title={sharedFull} className="text-xs text-muted-foreground">{shared}</p>}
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
            {figure.cells[at].map((cell, column) => <td key={figure.columns[column]} className="py-2 pr-3 wrap-anywhere"><Clause cell={cell} labels={[row, figure.columns[column]]} /></td>)}
          </tr>)}</tbody>
        </table>
      </div>
      <ul className="grid gap-3 sm:hidden" aria-label={figure.title}>
        {figure.rows.map((row, at) => <li key={row} className="grid gap-2 border-b pb-3 last:border-0 last:pb-0">
          <p className="text-sm font-medium wrap-anywhere">{row}</p>
          {figure.cells[at].map((cell, column) => <div key={figure.columns[column]} className="grid gap-1 wrap-anywhere">
            <p className="text-xs font-medium text-muted-foreground">{figure.columns[column]}</p>
            <Clause cell={cell} labels={[row, figure.columns[column]]} />
          </div>)}
        </li>)}
      </ul>
      {figure.caveats.length > 0 && <ul className="grid gap-0.5 text-xs text-muted-foreground">{figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}</ul>}
    </figure>
    <FrameControls label="Figure controls" download={{ busy, run, csv: () => downloadCsv(matrixGrid(figure)) }} onAdjust={onFocus}
      own={<DataControls grid={() => matrixGrid(figure)} />}>
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
