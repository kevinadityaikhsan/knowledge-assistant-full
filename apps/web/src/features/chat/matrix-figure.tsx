"use client";

import { Search, X } from "lucide-react";
import { useState } from "react";

import type { MatrixBlock, MatrixCell, MatrixPoint } from "@/lib/figures";
import { cn } from "@/lib/utils";

const UNVERIFIED = "Not verified from the selected passages";
const SCAN_CHARS = 96;

const joinPlace = (parts: (string | null | undefined)[], point: MatrixPoint) =>
  [...parts.filter(Boolean), `[${point.source}]${point.page ? `, p. ${point.page}` : ""}`].join(" · ");

const fullPlace = (point: MatrixPoint) => joinPlace([point.section, point.heading], point);

const shownPlace = (point: MatrixPoint, labels: string[]) => {
  const same = point.section && labels.some((label) => label.trim().toLowerCase() === point.section!.trim().toLowerCase());
  return joinPlace([same ? null : point.section, point.heading], point);
};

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
  const { short, trimmed } = !scan || expanded
    ? { short: point.text, trimmed: false }
    : point.quote && point.quote.length < point.text.length
      ? { short: point.quote, trimmed: true }
      : condensed(point.text);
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

function Clause({ cell, labels, scan, query }: { cell: MatrixCell; labels: string[]; scan: boolean; query: string }) {
  if (!cell.points.length) return <p className="text-sm text-muted-foreground italic">{UNVERIFIED}</p>;
  const full = new Set(cell.points.map(fullPlace));
  const shared = full.size === 1 ? shownPlace(cell.points[0], labels) : null;
  const sharedFull = full.size === 1 ? [...full][0] : undefined;
  const needle = query.trim().toLowerCase();
  const matches = (point: MatrixPoint) => !needle || point.text.toLowerCase().includes(needle) || point.heading.toLowerCase().includes(needle);
  return <div className="grid gap-0.5">
    {cell.points.length === 1
      ? <p className={cn(scan ? "text-[13px] leading-snug" : "text-sm leading-snug", !matches(cell.points[0]) && "opacity-30")}>
          <PointText point={cell.points[0]} scan={scan} query={query.trim()} />
        </p>
      : <ul className={cn("grid list-disc pl-4 leading-snug marker:text-muted-foreground", scan ? "gap-0.5 text-[13px]" : "gap-1 text-sm")}>
        {cell.points.map((point) => <li key={`${point.source}:${point.text}`} className={cn(!matches(point) && "opacity-30")}>
          <PointText point={point} scan={scan} query={query.trim()} />
          {!shared && <span title={fullPlace(point)} className="block text-[11px] text-muted-foreground">{shownPlace(point, labels)}</span>}
        </li>)}
      </ul>}
    {shared && <p title={sharedFull} className="text-[11px] text-muted-foreground">{shared}</p>}
  </div>;
}

/** Verbatim policy clause matrix block, showing filter controls only for dense matrices. */
export function MatrixBlockView({ block }: { block: MatrixBlock }) {
  const totalPoints = block.cells.reduce((sum, row) => sum + row.reduce((acc, cell) => acc + cell.points.length, 0), 0);
  const totalChars = block.cells.reduce((sum, row) => sum + row.reduce((acc, cell) => acc + cell.points.reduce((n, p) => n + p.text.length, 0), 0), 0);
  const dense = totalPoints >= 8 || totalChars > 1200;
  const [scan, setScan] = useState(dense);
  const [query, setQuery] = useState("");

  return <div className="grid gap-2">
    {dense && (
      <div className="flex flex-wrap items-center justify-end gap-1.5">
        <div className="relative">
          <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2 size-3 -translate-y-1/2 text-muted-foreground" />
          <input
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            aria-label="Filter clauses"
            placeholder="Filter clauses…"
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
        <div role="group" aria-label="Reading mode" data-matrix-mode className="inline-flex rounded-md border bg-muted/40 p-0.5 text-xs">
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
    <div className="hidden sm:block">
      <table className="w-full table-fixed border-collapse text-left">
        <caption className="sr-only">{block.title}</caption>
        <thead><tr className="border-b text-xs text-muted-foreground">
          <td className="w-[22%] py-1.5 pr-3" />
          {block.columns.map((column) => <th key={column} scope="col" className="py-1.5 pr-3 font-medium">{column}</th>)}
        </tr></thead>
        <tbody>{block.rows.map((row, at) => <tr key={row} className="border-b align-top last:border-0">
          <th scope="row" className={cn("pr-3 font-medium wrap-anywhere", scan ? "py-1.5 text-[13px]" : "py-2 text-sm")}>{row}</th>
          {block.cells[at].map((cell, column) => <td key={block.columns[column]} className={cn("pr-3 wrap-anywhere", scan ? "py-1.5" : "py-2")}><Clause cell={cell} labels={[row, block.columns[column]]} scan={scan} query={query} /></td>)}
        </tr>)}</tbody>
      </table>
    </div>
    <ul className="grid gap-3 sm:hidden" aria-label={block.title}>
      {block.rows.map((row, at) => <li key={row} className="grid gap-2 border-b pb-3 last:border-0 last:pb-0">
        <p className="text-sm font-medium wrap-anywhere">{row}</p>
        {block.cells[at].map((cell, column) => <div key={block.columns[column]} className="grid gap-1 wrap-anywhere">
          <p className="text-xs font-medium text-muted-foreground">{block.columns[column]}</p>
          <Clause cell={cell} labels={[row, block.columns[column]]} scan={scan} query={query} />
        </div>)}
      </li>)}
    </ul>
  </div>;
}
