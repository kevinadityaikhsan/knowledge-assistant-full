import type { BarFigure, DashboardFigure, LineFigure, MatrixFigure, TableFigure } from "@/lib/figures";

/** A ready figure as rows of text, the form every copy and download of its data shares. */
export interface FigureGrid {
  title: string;
  header: string[];
  rows: string[][];
  /** Whether each column holds numbers, which a pasted table aligns right. */
  numeric: boolean[];
}

const MISSING = "Missing";
const UNVERIFIED = "Not verified from the selected passages";

/** Each column that has addresses followed by its worksheet cells when the reader asked for them. */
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

export function tableGrid(figure: TableFigure, cells: boolean, order?: number[]): FigureGrid {
  const rows = (order ?? figure.rows.map((_, at) => at)).map((at) => figure.rows[at]);
  const numeric = figure.columns.map((column) => column.kind === "value");
  const text = rows.map((row) => row.text.map((item, at) => numeric[at] && row.values[at] === null ? MISSING : item ?? ""));
  return { title: figure.title, ...withCells(figure.columns.map((column) => column.name), text, rows.map((row) => row.cells), numeric, cells) };
}

export function barGrid(figure: BarFigure, cells: boolean, order?: number[]): FigureGrid {
  const rows = order ?? figure.categories.map((_, at) => at);
  const numeric = [false, ...figure.series.map(() => true)];
  const text = rows.map((at) => [figure.categories[at].label, ...figure.series.map((item) => item.values[at] === null ? MISSING : item.shown[at] ?? "")]);
  const addresses = rows.map((at) => [null, ...figure.series.map((item) => item.cells[at])]);
  return { title: figure.title, ...withCells([figure.category, ...figure.series.map((item) => item.name)], text, addresses, numeric, cells) };
}

export function lineGrid(figure: LineFigure, cells: boolean): FigureGrid {
  const numeric = [false, ...figure.periods.map(() => true)];
  const text = figure.lines.map((line) => [line.name, ...line.values.map((value, at) => value === null ? MISSING : line.shown[at] ?? "")]);
  const addresses = figure.lines.map((line) => [null, ...line.cells]);
  return { title: figure.title, ...withCells([figure.category, ...figure.periods], text, addresses, numeric, cells) };
}

export function matrixGrid(figure: MatrixFigure): FigureGrid {
  const rows = figure.rows.map((row, at) => [row, ...figure.cells[at].map((cell) =>
    cell.points.map((point) => `${point.text} [${point.source}]`).join("\n") || UNVERIFIED)]);
  return { title: figure.title, header: ["", ...figure.columns], rows, numeric: [false, ...figure.columns.map(() => false)] };
}

/** A dashboard's active tab as a spreadsheet grid, preferring its first table or chart panel. */
export function dashboardGrid(figure: DashboardFigure, cells: boolean, tabIndex: number): FigureGrid {
  const tab = figure.tabs[tabIndex] ?? figure.tabs[0];
  const tablePanel = tab?.panels.find((panel) => panel.figure.kind === "table");
  if (tablePanel && tablePanel.figure.kind === "table") return tableGrid(tablePanel.figure, cells);
  const first = tab?.panels[0]?.figure;
  if (first?.kind === "bar") return barGrid(first, cells);
  if (first?.kind === "line") return lineGrid(first, cells);
  const header = cells ? ["Metric", "Value", "Cell", "Change"] : ["Metric", "Value", "Change"];
  const rows = figure.kpis.map((kpi) => cells
    ? [kpi.label, kpi.shown, kpi.cell ?? "", kpi.delta_text ?? ""]
    : [kpi.label, kpi.shown, kpi.delta_text ?? ""]);
  return { title: figure.title, header, rows, numeric: cells ? [false, true, false, false] : [false, true, false] };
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

/** About four steps of 1, 2 or 5 times a power of ten from the lower to the upper bound. */
export function ticks(low: number, high: number): number[] {
  const raw = (high - low) / 4 || 1;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * power).find((value) => value >= raw) ?? raw;
  const start = Math.floor(low / step) * step;
  return Array.from({ length: Math.ceil((high - start) / step) + 1 }, (_, n) => +(start + n * step).toFixed(10));
}
