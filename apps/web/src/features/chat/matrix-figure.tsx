"use client";

import { Maximize2, PanelRightOpen, Search, X } from "lucide-react";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { DataControls, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { downloadCsv, matrixGrid } from "@/lib/figure-grid";
import type { MatrixCell, MatrixFigure, MatrixPoint } from "@/lib/figures";
import { cn } from "@/lib/utils";

const UNVERIFIED = "Not verified from the selected passages";
const SCAN_CHARS = 108;

const joinPlace = (parts: (string | null | undefined)[], point: MatrixPoint) =>
  [...parts.filter(Boolean), `[${point.source}]${point.page ? `, p. ${point.page}` : ""}`].join(" · ");

const fullPlace = (point: MatrixPoint) => joinPlace([point.section, point.heading], point);

const shownPlace = (point: MatrixPoint, labels: string[]) => {
  const same = point.section && labels.some((label) => label.trim().toLowerCase() === point.section!.trim().toLowerCase());
  return joinPlace([same ? null : point.section, point.heading], point);
};

/** Shortens a long multi-sentence obligation for scan mode while keeping full text one click away. */
function condensed(text: string): { short: string; trimmed: boolean } {
  if (text.length <= SCAN_CHARS) return { short: text, trimmed: false };
  const sentenceEnd = text.search(/[.!?](?:\s|$)/);
  if (sentenceEnd > 24 && sentenceEnd <= SCAN_CHARS) return { short: text.slice(0, sentenceEnd + 1), trimmed: true };
  const cut = text.lastIndexOf(" ", SCAN_CHARS);
  return { short: `${text.slice(0, cut > 40 ? cut : SCAN_CHARS).trimEnd()}…`, trimmed: true };
}

function HighlightedText({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  const lower = text.toLowerCase();
  const needle = query.toLowerCase();
  const parts: React.ReactNode[] = [];
  let cursor = 0;
  let at = lower.indexOf(needle, cursor);
  while (at !== -1) {
    if (at > cursor) parts.push(text.slice(cursor, at));
    parts.push(<mark key={at} className="rounded bg-primary/20 px-0.5 text-foreground">{text.slice(at, at + needle.length)}</mark>);
    cursor = at + needle.length;
    at = lower.indexOf(needle, cursor);
  }
  if (cursor < text.length) parts.push(text.slice(cursor));
  return <>{parts}</>;
}

function PointText({ point, scan, query }: { point: MatrixPoint; scan: boolean; query: string }) {
  const [expanded, setExpanded] = useState(false);
  const { short, trimmed } = scan && !expanded ? condensed(point.text) : { short: point.text, trimmed: false };
  return (
    <>
      <HighlightedText text={short} query={query} />
      {trimmed && (
        <button
          type="button"
          onClick={() => setExpanded(true)}
          className="ml-1 inline text-xs font-medium text-primary underline-offset-2 hover:underline"
        >
          Full clause
        </button>
      )}
    </>
  );
}

/** A cell's verified points, its source stated once when every point shares it. */
function Clause({ cell, labels, scan, query }: { cell: MatrixCell; labels: string[]; scan: boolean; query: string }) {
  if (!cell.points.length) return <p className="text-sm text-muted-foreground italic">{UNVERIFIED}</p>;
  const full = new Set(cell.points.map(fullPlace));
  const shared = full.size === 1 ? shownPlace(cell.points[0], labels) : null;
  const sharedFull = full.size === 1 ? [...full][0] : undefined;
  const needle = query.trim().toLowerCase();
  const matches = (point: MatrixPoint) => !needle || point.text.toLowerCase().includes(needle) || point.heading.toLowerCase().includes(needle);
  return <div className="grid gap-1">
    {cell.points.length === 1
      ? <p className={cn("text-sm leading-snug", !matches(cell.points[0]) && "opacity-30")}>
          <PointText point={cell.points[0]} scan={scan} query={query.trim()} />
        </p>
      : <ul className="grid list-disc gap-1 pl-4 text-sm leading-snug marker:text-muted-foreground">
        {cell.points.map((point) => <li key={`${point.source}:${point.text}`} className={cn(!matches(point) && "opacity-30")}>
          <PointText point={point} scan={scan} query={query.trim()} />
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
export function MatrixFigureView({
  id,
  figure,
  inCanvas = false,
  onFocus,
  onExpand,
  onOpenCanvas,
}: {
  id: string;
  figure: MatrixFigure;
  inCanvas?: boolean;
  onFocus?: () => void;
  onExpand?: () => void;
  onOpenCanvas?: () => void;
}) {
  const { captured, busy, run } = useSnapshotDownload<HTMLElement>(figure.title);
  const titleId = useId();
  const [scan, setScan] = useState(false);
  const [query, setQuery] = useState("");
  const totalPoints = figure.cells.reduce((sum, row) => sum + row.reduce((acc, cell) => acc + cell.points.length, 0), 0);
  const dense = totalPoints >= 4;

  return <div className="min-w-0">
    <figure ref={captured} aria-labelledby={titleId} className="grid gap-3 rounded-xl border bg-card p-4" data-figure={id}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <figcaption className="grid gap-0.5">
          <span id={titleId} className="text-sm font-semibold">{figure.title}</span>
          <span className="text-xs text-muted-foreground">{sourceLine(figure)}</span>
        </figcaption>
        {dense && (
          <div className="flex flex-wrap items-center gap-1.5">
            <div className="relative">
              <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2 size-3 -translate-y-1/2 text-muted-foreground" />
              <input
                type="text"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                aria-label="Filter obligations"
                placeholder="Filter obligations…"
                className="h-7 w-36 max-w-full rounded-md border bg-background pr-6 pl-6 text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:w-40"
              />
              {query && (
                <button
                  type="button"
                  aria-label="Clear filter"
                  onClick={() => setQuery("")}
                  className="absolute top-1/2 right-1.5 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground"
                >
                  <X className="size-3" />
                </button>
              )}
            </div>
            <div role="group" aria-label="Reading mode" data-matrix-mode className="inline-flex rounded-md border bg-muted/40 p-0.5 text-[11px]">
              <button
                type="button"
                aria-pressed={!scan}
                onClick={() => setScan(false)}
                className={cn("rounded px-2 py-0.5 font-medium transition-colors", !scan ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground")}
              >
                Verbatim
              </button>
              <button
                type="button"
                aria-pressed={scan}
                onClick={() => setScan(true)}
                className={cn("rounded px-2 py-0.5 font-medium transition-colors", scan ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground")}
              >
                Scannable
              </button>
            </div>
          </div>
        )}
      </div>
      <div className="hidden sm:block">
        <table className="w-full table-fixed border-collapse text-left">
          <caption className="sr-only">{figure.title}</caption>
          <thead><tr className="border-b text-xs text-muted-foreground">
            <td className="w-[22%] py-1.5 pr-3" />
            {figure.columns.map((column) => <th key={column} scope="col" className="py-1.5 pr-3 font-medium">{column}</th>)}
          </tr></thead>
          <tbody>{figure.rows.map((row, at) => <tr key={row} className="border-b align-top last:border-0">
            <th scope="row" className="py-2 pr-3 text-sm font-medium wrap-anywhere">{row}</th>
            {figure.cells[at].map((cell, column) => <td key={figure.columns[column]} className="py-2 pr-3 wrap-anywhere"><Clause cell={cell} labels={[row, figure.columns[column]]} scan={scan} query={query} /></td>)}
          </tr>)}</tbody>
        </table>
      </div>
      <ul className="grid gap-3 sm:hidden" aria-label={figure.title}>
        {figure.rows.map((row, at) => <li key={row} className="grid gap-2 border-b pb-3 last:border-0 last:pb-0">
          <p className="text-sm font-medium wrap-anywhere">{row}</p>
          {figure.cells[at].map((cell, column) => <div key={figure.columns[column]} className="grid gap-1 wrap-anywhere">
            <p className="text-xs font-medium text-muted-foreground">{figure.columns[column]}</p>
            <Clause cell={cell} labels={[row, figure.columns[column]]} scan={scan} query={query} />
          </div>)}
        </li>)}
      </ul>
      {figure.caveats.length > 0 && <ul className="grid gap-0.5 text-xs text-muted-foreground">{figure.caveats.map((caveat) => <li key={caveat}>{caveat}</li>)}</ul>}
    </figure>
    <FrameControls label="Figure controls" download={{ busy, run, csv: () => downloadCsv(matrixGrid(figure)) }} onAdjust={onFocus}
      own={<DataControls grid={() => matrixGrid(figure)} />}>
      {!inCanvas && onOpenCanvas && <Button size="icon-xs" variant="ghost" aria-label="Open in Insight Canvas" title="Open in Insight Canvas" onClick={onOpenCanvas} className="hidden lg:inline-flex"><PanelRightOpen /></Button>}
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand figure" title="Expand figure" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>
  </div>;
}
