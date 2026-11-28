"use client";

import { BarChart3, ClipboardCopy, Download, FileSpreadsheet, FileText, FileType, Grid3x3, ImageIcon, LoaderCircle, Maximize2, Pencil, Table2 } from "lucide-react";
import { type ReactNode, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { copyGrid, type FigureGrid } from "@/lib/figure-grid";
import type { DownloadFormat } from "@/lib/generative-ui/download";
import { cn } from "@/lib/utils";

const FORMATS: { format: DownloadFormat; label: string; icon: ReactNode }[] = [
  { format: "pdf", label: "pdf", icon: <FileType aria-hidden /> },
  { format: "png", label: "img", icon: <ImageIcon aria-hidden /> },
  { format: "docx", label: "doc", icon: <FileText aria-hidden /> },
];

/** Captures a host figure with its saved title visible during export. */
export function useSnapshotDownload<T extends HTMLElement>(title: string) {
  const captured = useRef<T>(null);
  const [busy, setBusy] = useState(false);
  async function run(format: DownloadFormat) {
    if (!captured.current || busy) return;
    setBusy(true);
    try {
      const [{ toJpeg, toPng }, { downloadSnapshot }] = await Promise.all([import("html-to-image"), import("@/lib/generative-ui/download")]);
      const node = captured.current;
      node.dataset.exporting = "true";
      const width = Math.max(node.offsetWidth, ...[...node.querySelectorAll<HTMLElement>(".overflow-x-auto")].map((s) => node.offsetWidth + s.scrollWidth - s.clientWidth));
      const height = node.offsetHeight;
      const options = { width, style: { width: `${width}px` }, pixelRatio: Math.min(2, Math.sqrt(12_000_000 / Math.max(1, width * height))), backgroundColor: getComputedStyle(document.body).backgroundColor };
      await downloadSnapshot(format === "pdf" ? await toJpeg(node, { ...options, quality: 0.95 }) : await toPng(node, options), title, format);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The visual could not be downloaded.");
    } finally {
      if (captured.current) delete captured.current.dataset.exporting;
      setBusy(false);
    }
  }
  return { captured, busy, run: (format: DownloadFormat) => void run(format) };
}

/** Hover/focus action group for a visual card or expanded viewer. */
export function FrameControls({ label, view, onToggleView, grid, cells, onCells, download, onAdjust, onExpand, revealOnHover = false, children }: {
  label: string; view?: "chart" | "table"; onToggleView?: () => void; grid?: () => FigureGrid; cells?: boolean; onCells?: () => void;
  download?: { busy: boolean; disabled?: boolean; run: (format: DownloadFormat) => void; csv?: () => void };
  onAdjust?: () => void; onExpand?: () => void; revealOnHover?: boolean; children?: ReactNode;
}) {
  async function copy() {
    if (!grid) return;
    try { await copyGrid(grid()); toast.success("Copied."); } catch { toast.error("Could not copy."); }
  }
  return (
    <div data-read-anchor role="group" aria-label={label} className={cn("mt-1 flex flex-wrap justify-end gap-0.5 text-muted-foreground transition-opacity",
      revealOnHover && "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 pointer-coarse:opacity-100")}>
      {onToggleView && <Button size="xs" variant="ghost" aria-pressed={view === "table"} onClick={onToggleView}>{view === "chart" ? <><Table2 /> Table</> : <><BarChart3 /> Chart</>}</Button>}
      {onCells && <Button size="xs" variant="ghost" aria-pressed={cells} onClick={onCells}><Grid3x3 /> Cells</Button>}
      {grid && <Button size="xs" variant="ghost" onClick={() => void copy()}><ClipboardCopy /> Copy</Button>}
      {download && (
        <DropdownMenu>
          <DropdownMenuTrigger openOnHover closeDelay={150} render={<Button size="xs" variant="ghost" disabled={download.disabled || download.busy} />}>
            {download.busy ? <LoaderCircle className="animate-spin" /> : <Download />} {download.busy ? "Downloading…" : "Download"}
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-max min-w-0 p-1">
            {FORMATS.map((item) => <DropdownMenuItem key={item.format} className="min-h-8 gap-2 px-2 pointer-coarse:min-h-10" onClick={() => download.run(item.format)}>{item.icon}{item.label}</DropdownMenuItem>)}
            {download.csv && <DropdownMenuItem className="min-h-8 gap-2 px-2 pointer-coarse:min-h-10" onClick={download.csv}><FileSpreadsheet aria-hidden />csv</DropdownMenuItem>}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      {onAdjust && <Button size="xs" variant="ghost" onClick={onAdjust}><Pencil /> Adjust</Button>}
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand visual" title="Expand visual" onClick={onExpand}><Maximize2 /></Button>}
      {children}
    </div>
  );
}
