"use client";

import { ClipboardCopy, Download, FileSpreadsheet, FileText, FileType, Grid3x3, ImageIcon, LoaderCircle, Pencil } from "lucide-react";
import { type ReactNode, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { cellRange, copyGrid, type FigureGrid } from "@/lib/figure-grid";
import type { DownloadFormat } from "@/lib/generative-ui/download";

const FORMATS: { format: DownloadFormat; label: string; icon: ReactNode }[] = [
  { format: "pdf", label: "pdf", icon: <FileType aria-hidden /> },
  { format: "png", label: "img", icon: <ImageIcon aria-hidden /> },
  { format: "docx", label: "doc", icon: <FileText aria-hidden /> },
];

/** A host element captured as an image for the PDF, PNG and Word encoders, one download at a time. */
export function useSnapshotDownload<T extends HTMLElement>(title: string) {
  const captured = useRef<T>(null);
  const [busy, setBusy] = useState(false);
  async function run(format: DownloadFormat) {
    if (!captured.current || busy) return;
    setBusy(true);
    try {
      const [{ toJpeg, toPng }, { downloadSnapshot }] = await Promise.all([import("html-to-image"), import("@/lib/generative-ui/download")]);
      const node = captured.current;
      // A table scrolled sideways on a phone exports whole, at the width its widest scroller needs.
      const width = Math.max(node.offsetWidth, ...[...node.querySelectorAll<HTMLElement>(".overflow-x-auto")]
        .map((scroller) => node.offsetWidth + scroller.scrollWidth - scroller.clientWidth));
      const height = node.offsetHeight;
      // Browsers refuse canvases much beyond 12 megapixels, so a tall figure exports at a lower ratio.
      const options = { width, style: { width: `${width}px` }, pixelRatio: Math.min(2, Math.sqrt(12_000_000 / (width * height))), backgroundColor: getComputedStyle(document.body).backgroundColor };
      const snapshot = format === "pdf" ? await toJpeg(captured.current, { ...options, quality: 0.95 }) : await toPng(captured.current, options);
      await downloadSnapshot(snapshot, title, format);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The figure could not be downloaded.");
    } finally {
      setBusy(false);
    }
  }
  return { captured, busy, run: (format: DownloadFormat) => void run(format) };
}

/** A figure's verified headline or title, subtitle, unit cue, and source with its cell range. */
export function FigureCaption({ titleId, title, headline, subtitle, unit, source, cells }: {
  titleId: string;
  title: string;
  headline?: string | null;
  subtitle?: string | null;
  unit?: string | null;
  source: { n: number; document: string; worksheet: string };
  cells?: (string | null)[];
}) {
  const range = cells && cellRange(cells);
  const meta = [headline ? title : null, subtitle, unit && !title.includes(unit) && !(subtitle ?? "").includes(unit) ? `Unit: ${unit}` : null]
    .filter(Boolean)
    .join(" · ");
  return <figcaption className="grid gap-0.5">
    <span id={titleId} className="text-sm font-semibold leading-snug">{headline || title}</span>
    {meta && <span className="text-xs font-medium text-muted-foreground">{meta}</span>}
    <span className="text-xs text-muted-foreground">
      Source [{source.n}] · {source.document}{source.worksheet ? ` · ${source.worksheet}` : ""}{range ? ` · ${range.includes(":") ? "cells" : "cell"} ${range}` : ""}
    </span>
  </figcaption>;
}

/** Compact deterministic metrics computed on the server from the figure's bound values. */
export function InsightStrip({ items }: { items: { label: string; value: string }[] }) {
  if (!items.length) return null;
  return <ul aria-label="Key metrics" data-insights className="flex flex-wrap gap-1.5 text-xs">
    {items.map((item) => <li key={item.label} className="inline-flex max-w-full flex-wrap items-baseline gap-x-1.5 rounded-md border bg-muted/35 px-2 py-0.5 wrap-anywhere">
      <span className="text-muted-foreground">{item.label}</span>
      <span className="font-medium text-foreground tabular-nums">{item.value}</span>
    </li>)}
  </ul>;
}

/** A value's worksheet address: inline when the reader shows cells, and otherwise only to assistive technology. */
export function CellAddress({ cell, shown }: { cell: string | null; shown: boolean }) {
  if (!cell) return null;
  return shown ? <span data-address className="ml-2 text-xs text-muted-foreground"><span className="sr-only">, cell </span>{cell}</span> : <span className="sr-only">, cell {cell}</span>;
}

/** The figure's Cells and Copy table controls, the copy following the order and cells shown. */
export function DataControls({ cells, onCells, grid, copy: copyable = true }: { cells?: boolean; onCells?: () => void; grid: () => FigureGrid; copy?: boolean }) {
  async function copy() {
    try {
      await copyGrid(grid());
      toast.success("The table is copied.");
    } catch {
      toast.error("The table couldn't be copied.");
    }
  }
  return <>
    {onCells && <Button size="xs" variant="ghost" aria-pressed={cells} onClick={onCells}><Grid3x3 /> Cells</Button>}
    {copyable && <Button size="xs" variant="ghost" onClick={() => void copy()}><ClipboardCopy /> Copy table</Button>}
  </>;
}

/** The controls every answer view shares: its own controls, Download, Adjust, then the rest. */
export function FrameControls({ label, own, download, onAdjust, children }: {
  label: string;
  own?: ReactNode;
  download?: { busy: boolean; disabled?: boolean; run: (format: DownloadFormat) => void; csv?: () => void };
  onAdjust?: () => void;
  children?: ReactNode;
}) {
  return <div data-read-anchor role="group" aria-label={label} className="mt-1 flex flex-wrap justify-end gap-0.5 text-muted-foreground">
    {own}
    {download && <DropdownMenu>
      <DropdownMenuTrigger openOnHover closeDelay={150} render={<Button size="xs" variant="ghost" disabled={download.disabled || download.busy} />}>
        {download.busy ? <LoaderCircle className="animate-spin" /> : <Download />} {download.busy ? "Downloading…" : "Download"}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-max min-w-0 p-1">
        {FORMATS.map((item) => <DropdownMenuItem key={item.format} className="min-h-8 gap-2 px-2 pointer-coarse:min-h-10" onClick={() => download.run(item.format)}>{item.icon}{item.label}</DropdownMenuItem>)}
        {download.csv && <DropdownMenuItem className="min-h-8 gap-2 px-2 pointer-coarse:min-h-10" onClick={download.csv}><FileSpreadsheet aria-hidden />csv</DropdownMenuItem>}
      </DropdownMenuContent>
    </DropdownMenu>}
    {onAdjust && <Button size="xs" variant="ghost" onClick={onAdjust}><Pencil /> Adjust</Button>}
    {children}
  </div>;
}
