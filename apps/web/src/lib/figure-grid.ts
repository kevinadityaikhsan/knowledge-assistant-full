import type { RenderView } from "@/lib/figures";

/** A ready block as rows of text, shared by clipboard copy and CSV export. */
export interface FigureGrid {
  title: string;
  header: string[];
  rows: string[][];
  /** Whether each column holds numbers, which a pasted table aligns right. */
  numeric: boolean[];
}
const MISSING = "Missing";
const UNVERIFIED = "Not verified from the selected passages";

/** Each column that has addresses followed by its worksheet cells when shown. */
function withCells(header: string[], rows: string[][], cells: (string | null)[][], numeric: boolean[], shown: boolean) {
  if (!shown) return { header, rows, numeric };
  const addressed = header.map((_, at) => cells.some((row) => row[at]));
  const spread = <T,>(items: T[], extra: (at: number) => T) => items.flatMap((item, at) => addressed[at] ? [item, extra(at)] : [item]);
  return {
    header: spread(header, (at) => `${header[at]} cell`),
    rows: rows.map((row, index) => spread(row, (at) => cells[index][at] ?? "")),
    numeric: spread(numeric, () => false),
  };
}

export function figureGrid(view: RenderView, cells: boolean): FigureGrid {
  if (view.form === "matrix") {
    const rows = view.rows.map((row, at) => [row, ...view.cells[at].map((cell) =>
      cell.points.map((point) => `${point.text} [${point.source}]`).join("\n") || UNVERIFIED)]);
    return { title: view.title, header: ["", ...view.columns], rows, numeric: [false, ...view.columns.map(() => false)] };
  }
  const header = [view.x_label, ...view.series.map((line) => line.name)];
  const numeric = [false, ...view.series.map((line) => line.points.some((point) => typeof point.value === "number"))];
  const text = view.items.map((item, at) => [item, ...view.series.map((line) => line.points[at]?.shown || MISSING)]);
  const addresses = view.items.map((_, at) => [view.item_cells?.[at] ?? null, ...view.series.map((line) => line.points[at]?.cell ?? null)]);
  if (view.series.length === 1 && view.reference?.shown) {
    text.unshift([view.reference.name, view.reference.shown]);
    addresses.unshift([view.reference.item_cell ?? null, view.reference.cell ?? null]);
  }
  return { title: view.title, ...withCells(header, text, addresses, numeric, cells) };
}
const flat = (text: string) => text.replace(/[\t\r\n]+/g, " ").trim();

/** Tab-separated rows, which a spreadsheet pastes into columns. */
export function gridText(grid: FigureGrid): string {
  return [grid.header, ...grid.rows].map((row) => row.map(flat).join("\t")).join("\n");
}

const escape = (text: string) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/** An HTML table with inline styles, which word processors and mail clients paste as a formatted table. */
export function gridHtml(grid: FigureGrid): string {
  const border = "border:1px solid #c8c8c8;padding:4px 8px;vertical-align:top";
  const cell = (tag: "th" | "td", text: string, at: number) =>
    `<${tag} style="${border};text-align:${grid.numeric[at] ? "right" : "left"}${tag === "th" ? ";background:#f2f2f2;font-weight:bold" : ""}">${escape(text).replace(/\n/g, "<br>")}</${tag}>`;
  const head = `<tr>${grid.header.map((text, at) => cell("th", text, at)).join("")}</tr>`;
  const body = grid.rows.map((row) => `<tr>${row.map((text, at) => cell("td", text, at)).join("")}</tr>`).join("");
  return `<table style="border-collapse:collapse;font-family:sans-serif;font-size:11pt"><caption style="text-align:left;font-weight:bold;padding:4px 0">${escape(grid.title)}</caption><thead>${head}</thead><tbody>${body}</tbody></table>`;
}

/** Comma-separated rows with quoted fields and a byte-order mark, which spreadsheets open as UTF-8. */
export function gridCsv(grid: FigureGrid): string {
  const field = (text: string) => /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  return "\uFEFF" + [grid.header, ...grid.rows].map((row) => row.map(field).join(",")).join("\r\n") + "\r\n";
}

/** Writes the table as HTML and as tab-separated text, or as text alone where the browser allows only that. */
export async function copyGrid(grid: FigureGrid): Promise<void> {
  const text = gridText(grid);
  if (typeof ClipboardItem === "undefined" || !navigator.clipboard.write) return navigator.clipboard.writeText(text);
  await navigator.clipboard.write([new ClipboardItem({
    "text/html": new Blob([gridHtml(grid)], { type: "text/html" }),
    "text/plain": new Blob([text], { type: "text/plain" }),
  })]);
}

export function downloadCsv(grid: FigureGrid): void {
  const url = URL.createObjectURL(new Blob([gridCsv(grid)], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `${grid.title.replace(/[^\p{L}\p{N} -]+/gu, " ").slice(0, 80).trim() || "Figure"}.csv`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}
