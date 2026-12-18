import type { Citation, DocumentStatus, KnowledgeDocument } from "@/lib/types";


export const STATUS_LABELS: Record<DocumentStatus, string> = {
  pending_review: "Pending review",
  queued: "Queued",
  processing: "Processing",
  indexed: "Active",
  inactive: "Inactive",
  failed: "Failed",
  rejected: "Rejected",
  replaced: "Replaced",
  deleted: "Deleted",
};

export const STAGE_LABELS: Record<string, string> = {
  ocr: "Reading the pages",
  parse: "Reading spreadsheet cells",
  tables: "Organizing its tables",
  summarize: "Describing it",
  chunk: "Splitting into passages",
  embed: "Embedding passages",
  extract: "Extracting facts",
  split: "Reading its statements",
  merge: "Linking entities",
  write: "Saving to the graph",
  suggest: "Writing its questions",
  compare: "Comparing versions",
  conflicts: "Checking for conflicts",
  finalize: "Finishing",
};

export const ACCEPTED_FILES = ".pdf,.doc,.docx,.xls,.xlsx,.csv,.ppt,.pptx,.png,.jpg,.jpeg";

const dateTime = new Intl.DateTimeFormat("en-GB", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "Asia/Jakarta",
});

export function formatDate(value: string | null | undefined): string {
  return value ? `${dateTime.format(new Date(value))} WIB` : "–";
}

const day = new Intl.DateTimeFormat("en-GB", { dateStyle: "long", timeZone: "Asia/Jakarta" });

/** The day alone, where the time of day says nothing. */
export function formatDay(value: string): string {
  return day.format(new Date(value));
}

const relative = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 31_536_000],
  ["month", 2_592_000],
  ["week", 604_800],
  ["day", 86_400],
  ["hour", 3_600],
  ["minute", 60],
];

/** "3 days ago", "in 5 minutes", or "just now" within a minute. */
export function formatRelative(value: string | null | undefined): string {
  if (!value) return "–";
  const seconds = (new Date(value).getTime() - Date.now()) / 1000;
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return relative.format(Math.round(seconds / size), unit);
  }
  return "just now";
}

/** Whether the document is a spreadsheet, which is kept as its original and has no PDF. */
export function isSpreadsheet({ source_format: format }: Pick<KnowledgeDocument, "source_format">): boolean {
  return ["xlsx", "xls", "csv"].includes(format);
}

/** A document's length: its pages, or a spreadsheet's worksheets. */
export function formatPageCount(document: Pick<KnowledgeDocument, "page_count" | "source_format">): string {
  const count = document.page_count;
  const unit = isSpreadsheet(document) ? "worksheet" : "page";
  return `${count} ${unit}${count === 1 ? "" : "s"}`;
}

export function initials(name: string): string {
  const words = name.match(/[\p{L}\p{N}]+/gu) ?? [];
  return ((words[0]?.[0] ?? "") + (words.length > 1 ? words[words.length - 1][0] : "")).toUpperCase();
}

export function formatUsd(value: number | undefined, digits = 2): string {
  if (value === undefined) return "–";
  if (value > 0 && value < 0.0001) return "<$0.0001";
  return `$${value.toFixed(value < 0.01 && value > 0 ? 4 : digits)}`;
}

export function formatCount(value: number | undefined): string {
  return value === undefined ? "–" : value.toLocaleString("en-US");
}

export function formatDuration(ms: number | null | undefined, digits: 0 | 1 = 1): string {
  if (ms === null || ms === undefined) return "–";
  const milliseconds = Math.round(ms);
  if (milliseconds < 1000) {
    if (digits === 0) return `${Math.round(ms / 1000)} s`;
    return `${milliseconds} ms`;
  }
  const seconds = Number((milliseconds / 1000).toFixed(digits));
  if (seconds < 60) return `${seconds.toFixed(digits)} s`;
  const whole = Math.round(milliseconds / 1000);
  return `${Math.floor(whole / 60)} min ${String(whole % 60).padStart(2, "0")} s`;
}

export function formatBytes(bytes: number): string {
  return bytes < 1024 * 1024 ? `${(bytes / 1024).toFixed(0)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function formatPages(start: number, end: number): string {
  return start === end ? `p. ${start}` : `pp. ${start}–${end}`;
}

export function citationLocation(citation: Pick<Citation, "worksheet" | "page_start" | "page_end">): string {
  return citation.worksheet ?? formatPages(citation.page_start, citation.page_end);
}

function columnNumber(letters: string): number {
  return [...letters].reduce((total, letter) => total * 26 + letter.charCodeAt(0) - 64, 0);
}

function columnLetters(column: number): string {
  let letters = "";
  for (let rest = column; rest > 0; rest = Math.floor((rest - 1) / 26)) letters = String.fromCharCode(65 + ((rest - 1) % 26)) + letters;
  return letters;
}

/** A worksheet citation's cells as Excel ranges, adjacent cells and rows joined, or its own range when it lists no cells. */
export function sheetRanges({ cells, cell_range }: Pick<Citation, "cells" | "cell_range">): string[] {
  if (!cells?.length) return cell_range ? [cell_range] : [];
  const rows = new Map<number, number[]>();
  for (const cell of cells) {
    const [, letters, row] = /^([A-Z]+)(\d+)$/.exec(cell) ?? [];
    if (letters) rows.set(Number(row), [...(rows.get(Number(row)) ?? []), columnNumber(letters)]);
  }
  // Each row's runs of adjacent columns, written as first and last column.
  const runs = (columns: number[]) => [...new Set(columns)].sort((a, b) => a - b)
    .reduce<[number, number][]>((found, column) => {
      const last = found.at(-1);
      if (last && column === last[1] + 1) last[1] = column;
      else found.push([column, column]);
      return found;
    }, []);
  const blocks: { top: number; bottom: number; runs: [number, number][] }[] = [];
  for (const row of [...rows.keys()].sort((a, b) => a - b)) {
    const own = runs(rows.get(row)!);
    const last = blocks.at(-1);
    if (last && last.bottom === row - 1 && JSON.stringify(last.runs) === JSON.stringify(own)) last.bottom = row;
    else blocks.push({ top: row, bottom: row, runs: own });
  }
  return blocks.flatMap(({ top, bottom, runs: spans }) => spans.map(([first, last]) => {
    const start = `${columnLetters(first)}${top}`;
    const end = `${columnLetters(last)}${bottom}`;
    return start === end ? start : `${start}:${end}`;
  }));
}

/** A range on its worksheet as Excel's Go To reads it, the sheet name quoted with its apostrophes doubled. */
export function excelReference(worksheet: string, range: string): string {
  return `'${worksheet.replaceAll("'", "''")}'!${range}`;
}

// Markdown marks, leaving underscores inside words.
const MARKUP = /^\s*(?:#+|>)\s*|[*|`]+|:?-{3,}:?|(?<![\p{L}\p{N}])_+|_+(?![\p{L}\p{N}])/gmu;

/** A stored Markdown passage's words on one line, for quotes and previews. */
export function plainWords(markdown: string): string {
  return markdown.replace(MARKUP, " ").replace(/\s+/g, " ").trim();
}
