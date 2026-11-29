"use client";

import { Download, FileSpreadsheet, FileText, FileType, ImageIcon, LoaderCircle, Pencil } from "lucide-react";
import { type ReactNode, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import type { DownloadFormat } from "@/lib/generative-ui/download";
import { cn } from "@/lib/utils";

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
    const node = captured.current;
    const heading = document.createElement("p");
    heading.className = "mb-2 text-sm font-semibold";
    heading.textContent = title;
    node.prepend(heading);
    try {
      const [{ toJpeg, toPng }, { downloadSnapshot }] = await Promise.all([import("html-to-image"), import("@/lib/generative-ui/download")]);
      // A table scrolled sideways on a phone exports whole, at the width its widest scroller needs.
      const width = Math.max(node.offsetWidth, ...[...node.querySelectorAll<HTMLElement>(".overflow-x-auto")]
        .map((scroller) => node.offsetWidth + scroller.scrollWidth - scroller.clientWidth));
      const height = node.offsetHeight;
      // Browsers refuse canvases much beyond 12 megapixels, so a tall visual exports at a lower ratio.
      const options = { width, style: { width: `${width}px` }, pixelRatio: Math.min(2, Math.sqrt(12_000_000 / (width * height))), backgroundColor: getComputedStyle(document.body).backgroundColor };
      const snapshot = format === "pdf" ? await toJpeg(node, { ...options, quality: 0.95 }) : await toPng(node, options);
      await downloadSnapshot(snapshot, title, format);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The visual could not be downloaded.");
    } finally {
      heading.remove();
      setBusy(false);
    }
  }
  return { captured, busy, run: (format: DownloadFormat) => void run(format) };
}

export function FrameControls({ label, own, quiet, download, onAdjust, children }: {
  label: string;
  own?: ReactNode;
  quiet?: boolean;
  download?: { busy: boolean; disabled?: boolean; run: (format: DownloadFormat) => void; csv?: () => void };
  onAdjust?: () => void;
  children?: ReactNode;
}) {
  return <div data-read-anchor role="group" aria-label={label} className={cn("mt-1 flex flex-wrap justify-end gap-0.5 text-muted-foreground",
    quiet && "pointer-fine:opacity-0 pointer-fine:group-hover/figure:opacity-100 pointer-fine:focus-within:opacity-100")}>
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
