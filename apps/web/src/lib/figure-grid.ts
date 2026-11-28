import type { BarBlock, KpiRowBlock, LineBlock, MatrixBlock, TableBlock, VisualBlock, VisualContent } from "@/lib/figures";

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

export function tableGrid(block: TableBlock, cells: boolean, order?: number[]): FigureGrid {
  const rows = (order ?? block.rows.map((_, at) => at)).map((at) => block.rows[at]);
  const numeric = block.columns.map((column) => column.kind === "value");
  const text = rows.map((row) => row.text.map((item, at) => numeric[at] && row.values[at] === null ? MISSING : item ?? ""));
  return { title: block.title, ...withCells(block.columns.map((column) => column.name), text, rows.map((row) => row.cells), numeric, cells) };
}

export function barGrid(block: BarBlock, cells: boolean, order?: number[]): FigureGrid {
  const rows = order ?? block.categories.map((_, at) => at);
  const numeric = [false, ...block.series.map(() => true)];
  const text = rows.map((at) => [block.categories[at].label, ...block.series.map((item) => item.values[at] === null ? MISSING : item.shown[at] ?? "")]);
  const addresses = rows.map((at) => [null, ...block.series.map((item) => item.cells[at])]);
  return { title: block.title, ...withCells([block.category, ...block.series.map((item) => item.name)], text, addresses, numeric, cells) };
}

export function lineGrid(block: LineBlock, cells: boolean): FigureGrid {
  const numeric = [false, ...block.periods.map(() => true)];
  const text = block.lines.map((line) => [line.name, ...line.values.map((value, at) => value === null ? MISSING : line.shown[at] ?? "")]);
  const addresses = block.lines.map((line) => [null, ...line.cells]);
  return { title: block.title, ...withCells([block.category, ...block.periods], text, addresses, numeric, cells) };
}

export function matrixGrid(block: MatrixBlock): FigureGrid {
  const rows = block.rows.map((row, at) => [row, ...block.cells[at].map((cell) =>
    cell.points.map((point) => `${point.text} [${point.source}]`).join("\n") || UNVERIFIED)]);
  return { title: block.title, header: ["", ...block.columns], rows, numeric: [false, ...block.columns.map(() => false)] };
}

export function kpiGrid(title: string, block: KpiRowBlock, cells: boolean): FigureGrid {
  const hasCells = cells && block.items.some((item) => item.cell);
  const header = hasCells ? ["Metric", "Value", "Cell", "Change"] : ["Metric", "Value", "Change"];
  const rows = block.items.map((kpi) => hasCells
    ? [kpi.label, kpi.shown, kpi.cell ?? "", kpi.delta_text ?? ""]
    : [kpi.label, kpi.shown, kpi.delta_text ?? ""]);
  return { title, header, rows, numeric: hasCells ? [false, true, false, false] : [false, true, false] };
}

export function blockGrid(title: string, block: VisualBlock, cells: boolean, order?: number[]): FigureGrid {
  if (block.kind === "table") return tableGrid(block, cells, order);
  if (block.kind === "bar") return barGrid(block, cells, order);
  if (block.kind === "line") return lineGrid(block, cells);
  if (block.kind === "matrix") return matrixGrid(block);
  return kpiGrid(title, block, cells);
}

/** Primary spreadsheet grid for a single-block or multi-block visual. */
export function visualGrid(content: VisualContent, cells: boolean, order?: number[]): FigureGrid {
  if (content.blocks.length === 1) return blockGrid(content.title, content.blocks[0], cells, order);
  const preferred = content.blocks.find((b) => b.kind === "table")
    ?? content.blocks.find((b) => b.kind === "bar" || b.kind === "line")
    ?? content.blocks[0];
  return blockGrid(content.title, preferred, cells);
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

const ADDRESS = /^([A-Z]+)(\d+)$/;
const column = (letters: string) => [...letters].reduce((total, letter) => total * 26 + letter.charCodeAt(0) - 64, 0);
const letters = (n: number): string => n > 0 ? letters(Math.floor((n - 1) / 26)) + String.fromCharCode(65 + ((n - 1) % 26)) : "";

/** The worksheet range that holds every address, such as I28:I50, or one cell's own address. */
export function cellRange(cells: (string | null)[]): string | null {
  const found = cells.flatMap((cell) => { const match = cell ? ADDRESS.exec(cell) : null; return match ? [[column(match[1]), Number(match[2])]] : []; });
  if (!found.length) return null;
  const [left, right] = [Math.min(...found.map(([c]) => c)), Math.max(...found.map(([c]) => c))];
  const [top, bottom] = [Math.min(...found.map(([, r]) => r)), Math.max(...found.map(([, r]) => r))];
  const start = `${letters(left)}${top}`, end = `${letters(right)}${bottom}`;
  return start === end ? start : `${start}:${end}`;
}
