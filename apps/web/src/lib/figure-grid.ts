import type { ChartSpec, MatrixBlock, SubViewSpec, TableSpec, VisualContent } from "@/lib/figures";

/** A ready visual as rows of text, shared by clipboard copy and CSV export. */
export interface FigureGrid {
  title: string;
  header: string[];
  rows: string[][];
  numeric: boolean[];
}

const UNVERIFIED = "Not verified from the selected passages";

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

export function chartGrid(spec: ChartSpec, cells: boolean): FigureGrid {
  const numeric = [false, ...spec.series.map(() => true)];
  const header = [spec.x_label || "Item", ...spec.series.map((s) => s.name)];
  const rows = spec.items.map((item, idx) => [item.label, ...spec.series.map((s) => s.shown[idx] ?? "")]);
  const addresses = spec.items.map((_, idx) => [null, ...spec.series.map((s) => s.cells[idx] ?? null)]);
  return { title: spec.title, ...withCells(header, rows, addresses, numeric, cells) };
}

export function tableSpecGrid(spec: TableSpec, cells: boolean): FigureGrid {
  const header = spec.columns.map((c) => c.label);
  const numeric = spec.columns.map((c) => c.numeric);
  const rows = spec.rows.map((r) => r.text);
  const addresses = spec.rows.map((r) => r.cells);
  return { title: spec.title, ...withCells(header, rows, addresses, numeric, cells) };
}

export function matrixGrid(block: MatrixBlock): FigureGrid {
  const rows = block.rows.map((row, at) => [row, ...block.cells[at].map((cell) =>
    cell.points.map((point) => `${point.text} [${point.source}]`).join("\n") || UNVERIFIED)]);
  return { title: block.title, header: ["", ...block.columns], rows, numeric: [false, ...block.columns.map(() => false)] };
}

export function subViewGrid(spec: SubViewSpec, cells: boolean): FigureGrid {
  if (spec.form === "table") return tableSpecGrid(spec, cells);
  if (spec.form === "stat") {
    const has = cells && !!spec.stat.cell;
    return {
      title: spec.title,
      header: has ? ["Metric", "Value", "Cell"] : ["Metric", "Value"],
      rows: [has ? [spec.stat.label, spec.stat.shown, spec.stat.cell ?? ""] : [spec.stat.label, spec.stat.shown]],
      numeric: has ? [false, true, false] : [false, true],
    };
  }
  return chartGrid(spec, cells);
}

export function visualGrid(content: VisualContent, cells: boolean): FigureGrid {
  if (content.form === "matrix") return matrixGrid(content.matrix);
  if (content.form === "overview") {
    const primary = content.views.find((v) => v.form !== "stat") ?? content.views[0];
    return primary ? subViewGrid(primary, cells) : { title: content.title, header: [], rows: [], numeric: [] };
  }
  return subViewGrid(content, cells);
}

const flat = (text: string) => text.replace(/[\t\r\n]+/g, " ").trim();

export function gridText(grid: FigureGrid): string {
  return [grid.header, ...grid.rows].map((row) => row.map(flat).join("\t")).join("\n");
}

const escape = (text: string) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

export function gridHtml(grid: FigureGrid): string {
  const border = "border:1px solid #c8c8c8;padding:4px 8px;vertical-align:top";
  const cell = (tag: "th" | "td", text: string, at: number) =>
    `<${tag} style="${border};text-align:${grid.numeric[at] ? "right" : "left"}${tag === "th" ? ";background:#f2f2f2;font-weight:bold" : ""}">${escape(text).replace(/\n/g, "<br>")}</${tag}>`;
  const head = `<tr>${grid.header.map((text, at) => cell("th", text, at)).join("")}</tr>`;
  const body = grid.rows.map((row) => `<tr>${row.map((text, at) => cell("td", text, at)).join("")}</tr>`).join("");
  return `<table style="border-collapse:collapse;font-family:sans-serif;font-size:11pt"><caption style="text-align:left;font-weight:bold;padding:4px 0">${escape(grid.title)}</caption><thead>${head}</thead><tbody>${body}</tbody></table>`;
}

export function gridCsv(grid: FigureGrid): string {
  const field = (text: string) => /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  return "\uFEFF" + [grid.header, ...grid.rows].map((row) => row.map(field).join(",")).join("\r\n") + "\r\n";
}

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
  link.download = `${grid.title.replace(/[^\p{L}\p{N} -]+/gu, " ").slice(0, 80).trim() || "Visual"}.csv`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}
