"use client";

import type { PDFDocumentLoadingTask, PDFDocumentProxy } from "pdfjs-dist";
import { useCallback, useEffect, useRef, useState } from "react";

import { Skeleton } from "@/components/ui/skeleton";
import { type Box, quoteBoxes } from "@/lib/pdf-quotes";
import { cn } from "@/lib/utils";

// The build copies the library's worker, fonts and image decoders here.
const ASSETS = "/pdf-assets/";
const NO_QUOTES: string[] = [];

async function library() {
  const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");
  pdfjs.GlobalWorkerOptions.workerSrc = `${ASSETS}pdf.worker.min.mjs`;
  return pdfjs;
}

/** One page, drawn once it comes near the view, with its quotes marked like a highlighter would. */
function PdfSheet({ pdf, number, width, quotes, onMarked }: {
  pdf: PDFDocumentProxy;
  number: number;
  width: number;
  quotes: string[];
  onMarked?: (first: HTMLElement | null, missing: string[]) => void;
}) {
  const sheet = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const text = useRef<HTMLDivElement>(null);
  const marks = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);
  const [ratio, setRatio] = useState(1.414);
  const [drawn, setDrawn] = useState(0);
  const [boxes, setBoxes] = useState<Box[]>([]);

  useEffect(() => {
    if (!sheet.current) return;
    const observer = new IntersectionObserver(([entry]) => { if (entry.isIntersecting) setNear(true); }, { rootMargin: "800px" });
    observer.observe(sheet.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!near) return;
    let left = false;
    const stops: (() => void)[] = [];
    void (async () => {
      const [{ TextLayer }, page] = await Promise.all([library(), pdf.getPage(number)]);
      if (left || !canvas.current || !text.current) return;
      const base = page.getViewport({ scale: 1 });
      const scale = width / base.width;
      const viewport = page.getViewport({ scale });
      const density = Math.min(window.devicePixelRatio || 1, 2);
      setRatio(base.height / base.width);
      canvas.current.width = Math.round(viewport.width * density);
      canvas.current.height = Math.round(viewport.height * density);
      const painting = page.render({ canvas: canvas.current, viewport, transform: [density, 0, 0, density, 0, 0] });
      stops.push(() => painting.cancel());
      text.current.replaceChildren();
      text.current.style.setProperty("--total-scale-factor", String(scale));
      const layer = new TextLayer({ textContentSource: page.streamTextContent(), container: text.current, viewport });
      stops.push(() => layer.cancel());
      await Promise.all([painting.promise, layer.render()]);
      if (!left) setDrawn((count) => count + 1);
    })().catch(() => undefined);
    return () => { left = true; stops.forEach((stop) => stop()); };
  }, [pdf, number, width, near]);

  useEffect(() => {
    if (!drawn || !text.current) return;
    const found = quoteBoxes(text.current, quotes);
    queueMicrotask(() => {
      setBoxes(found.boxes);
      requestAnimationFrame(() => onMarked?.(marks.current?.querySelector("mark") ?? null, found.missing));
    });
  }, [drawn, quotes, onMarked]);

  return (
    <div ref={sheet} data-page={number} className="relative mx-auto bg-white shadow-sm" style={{ width, height: width * ratio }}>
      <canvas ref={canvas} className="absolute inset-0 size-full" />
      <div ref={marks} aria-hidden className="pointer-events-none absolute inset-0">
        {boxes.map((box, index) => (
          <mark key={index} className="absolute rounded-xs bg-[#ffe45c] mix-blend-multiply"
            style={{ left: `${box.left}%`, top: `${box.top}%`, width: `${box.width}%`, height: `${box.height}%` }} />
        ))}
      </div>
      <div ref={text} className="pdf-text absolute inset-0" />
    </div>
  );
}

/** A PDF opened at a page, with the quotes on that page marked and shown first. */
export function PdfView({ url, title, page, quotes = NO_QUOTES, className }: {
  url: string;
  title: string;
  page: number;
  quotes?: string[];
  className?: string;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [failed, setFailed] = useState(false);
  const [width, setWidth] = useState(0);
  const [missing, setMissing] = useState<string[]>([]);

  useEffect(() => {
    let left = false;
    let task: PDFDocumentLoadingTask | undefined;
    library().then(({ getDocument }) => {
      if (left) return;
      task = getDocument({ url, cMapUrl: `${ASSETS}cmaps/`, standardFontDataUrl: `${ASSETS}standard_fonts/`, wasmUrl: `${ASSETS}wasm/`, iccUrl: `${ASSETS}iccs/` });
      return task.promise.then((loaded) => { if (!left) setPdf(loaded); });
    }).catch(() => { if (!left) setFailed(true); });
    return () => { left = true; void task?.destroy(); };
  }, [url]);

  useEffect(() => {
    const view = scroller.current;
    if (!view) return;
    let timer = 0;
    // The width settles before the pages are drawn again, as a panel may still be opening.
    const observer = new ResizeObserver(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => setWidth(Math.floor(view.clientWidth) - 16), 120);
    });
    observer.observe(view);
    return () => { observer.disconnect(); window.clearTimeout(timer); };
  }, []);

  const ready = !!pdf && width > 0;
  useEffect(() => {
    if (ready) scroller.current?.querySelector(`[data-page="${page}"]`)?.scrollIntoView({ block: "start" });
  }, [ready, page]);

  const showMarked = useCallback((first: HTMLElement | null, unmarked: string[]) => {
    first?.scrollIntoView({ block: "center" });
    setMissing(unmarked);
  }, []);

  return (
    <div className={cn("flex min-h-0 flex-1 flex-col gap-2", className)}>
      {missing.length > 0 && (
        <div className="max-h-32 shrink-0 overflow-y-auto rounded-md border bg-card px-3 py-2 text-sm">
          <p className="text-xs text-muted-foreground">On this page it says</p>
          {missing.map((quote) => <p key={quote} className="mt-1"><mark className="rounded-xs bg-mark box-decoration-clone px-0.5 text-mark-foreground">{quote}</mark></p>)}
        </div>
      )}
      <div ref={scroller} role="document" aria-label={title} tabIndex={0}
        className="min-h-0 flex-1 overflow-y-auto rounded-md border bg-muted p-2 outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
        {failed ? <p role="alert" className="p-4 text-sm">This PDF can&apos;t be shown here. Open it in a new tab instead.</p>
          : !ready || !pdf ? <Skeleton className="h-full w-full" />
            : <div className="grid gap-2">
              {Array.from({ length: pdf.numPages }, (_, index) => index + 1).map((number) => (
                <PdfSheet key={number} pdf={pdf} number={number} width={width} quotes={number === page ? quotes : NO_QUOTES}
                  onMarked={number === page && quotes.length ? showMarked : undefined} />
              ))}
            </div>}
      </div>
    </div>
  );
}
