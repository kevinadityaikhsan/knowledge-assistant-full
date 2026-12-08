"use client";

import { Download, FileSpreadsheet, FileText, FileType, ImageIcon, LoaderCircle, Pencil } from "lucide-react";
import { type ReactNode, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import type { DownloadFormat } from "@/lib/generative-ui/download";
import { cn } from "@/lib/utils";

const FORMATS: { format: DownloadFormat; label: string; icon: ReactNode }[] = [
  { format: "png", label: "PNG", icon: <ImageIcon aria-hidden /> },
  { format: "pdf", label: "PDF", icon: <FileType aria-hidden /> },
  { format: "docx", label: "Word", icon: <FileText aria-hidden /> },
];

/** Figures reach past the text column while the chat has the page to itself. */
export const FIGURE_WIDTH = "xl:group-data-alone/chat:-mx-14";

// Elements that scroll sideways on a phone: the app's own, CopilotKit's tables and display formulas.
const SCROLLERS = ".overflow-x-auto, .a2ui-std-table-wrap, .katex-display";

/** Resolves once no chart or flowchart in the node is still loading, or after ten seconds. */
function settled(node: HTMLElement): Promise<void> {
  return new Promise((resolve) => {
    if (!node.querySelector("[data-chart-pending]")) return resolve();
    const observer = new MutationObserver(() => { if (!node.querySelector("[data-chart-pending]")) finish(); });
    const timer = setTimeout(() => finish(), 10_000);
    function finish() { observer.disconnect(); clearTimeout(timer); resolve(); }
    observer.observe(node, { childList: true, subtree: true });
  });
}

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
      await settled(node);
      node.dataset.exporting = "true";
      // A table scrolled sideways on a phone exports whole, at the width its widest scroller needs.
      const width = Math.max(node.offsetWidth, ...[...node.querySelectorAll<HTMLElement>(SCROLLERS)]
        .map((scroller) => node.offsetWidth + scroller.scrollWidth - scroller.clientWidth));
      const height = node.offsetHeight;
      // Browsers refuse canvases much beyond 12 megapixels, so a tall visual exports at a lower ratio.
      const options = { width, style: { width: `${width}px` }, pixelRatio: Math.min(2, Math.sqrt(12_000_000 / (width * height))), backgroundColor: getComputedStyle(document.body).backgroundColor };
      const snapshot = format === "pdf" ? await toJpeg(node, { ...options, quality: 0.95 }) : await toPng(node, options);
      await downloadSnapshot(snapshot, title, format);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The visual could not be downloaded.");
    } finally {
      delete captured.current?.dataset.exporting;
      setBusy(false);
    }
  }
  return { captured, busy, run: (format: DownloadFormat) => void run(format) };
}

/** A visual's actions, shown on hover and keyboard focus and always on touch screens. */
export function FrameControls({ label, own, download, onAdjust, children, reveal = false }: {
  label: string;
  own?: ReactNode;
  download?: { busy: boolean; disabled?: boolean; run: (format: DownloadFormat) => void; csv?: () => void };
  onAdjust?: () => void;
  children?: ReactNode;
  reveal?: boolean;
}) {
  return <div data-read-anchor role="group" aria-label={label} className={cn("mt-1 flex flex-wrap justify-end gap-0.5 text-muted-foreground",
    reveal && "opacity-0 transition-opacity group-hover/frame:opacity-100 group-focus-within/frame:opacity-100 pointer-coarse:opacity-100")}>
    {own}
    {download && <DropdownMenu>
      <DropdownMenuTrigger openOnHover closeDelay={150} render={<Button size="xs" variant="ghost" disabled={download.disabled || download.busy} />}>
        {download.busy ? <LoaderCircle className="animate-spin" /> : <Download />} {download.busy ? "Downloading…" : "Download"}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-max min-w-0 p-1">
        {FORMATS.map((item) => <DropdownMenuItem key={item.format} className="min-h-8 gap-2 px-2 pointer-coarse:min-h-10" onClick={() => download.run(item.format)}>{item.icon}{item.label}</DropdownMenuItem>)}
        {download.csv && <DropdownMenuItem className="min-h-8 gap-2 px-2 pointer-coarse:min-h-10" onClick={download.csv}><FileSpreadsheet aria-hidden />CSV</DropdownMenuItem>}
      </DropdownMenuContent>
    </DropdownMenu>}
    {onAdjust && <Button size="xs" variant="ghost" onClick={onAdjust}><Pencil /> Adjust</Button>}
    {children}
  </div>;
}
