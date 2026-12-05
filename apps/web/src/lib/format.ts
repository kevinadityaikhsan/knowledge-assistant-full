import type { Citation, DocumentStatus } from "@/lib/types";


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

export function formatPageCount(pages: number): string {
  return `${pages} ${pages === 1 ? "page" : "pages"}`;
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

export function citationLocation(citation: Pick<Citation, "worksheet" | "cell_range" | "page_start" | "page_end">): string {
  return citation.worksheet
    ? `${citation.worksheet}!${citation.cell_range ?? ""}`
    : formatPages(citation.page_start, citation.page_end);
}

// Markdown marks, leaving underscores inside words.
const MARKUP = /^\s*(?:#+|>)\s*|[*|`]+|:?-{3,}:?|(?<![\p{L}\p{N}])_+|_+(?![\p{L}\p{N}])/gmu;

/** A stored Markdown passage's words on one line, for quotes and previews. */
export function plainWords(markdown: string): string {
  return markdown.replace(MARKUP, " ").replace(/\s+/g, " ").trim();
}
