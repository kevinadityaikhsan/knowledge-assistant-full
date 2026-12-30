"use client";

import type { PDFDocumentProxy } from "pdfjs-dist";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { Button } from "@/components/ui/button";
import { drawnBoxes } from "@/lib/drawn-words";
import { type Box, type Placed, quoteBoxes } from "@/lib/pdf-quotes";
import type { Quote } from "@/lib/types";
import { cn } from "@/lib/utils";

// The build copies the library's worker, fonts and image decoders here.
const ASSETS = "/pdf-assets/";
const NO_QUOTES: Quote[] = [];
// Documents kept open for the session, so a citation of one already read opens at once.
const KEPT = 4;
// The longest a page stays hidden while its marks are found, after which it shows without them.
const PLACING_MS = 1500;

const opened = new Map<string, Promise<PDFDocumentProxy>>();

async function library() {
  const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");
  pdfjs.GlobalWorkerOptions.workerSrc = `${ASSETS}pdf.worker.min.mjs`;
  return pdfjs;
}

/** A document's PDF, loaded once and kept for the session, the least recently read leaving first. */
function openPdf(documentId: string, link: () => Promise<string>): Promise<PDFDocumentProxy> {
  let pdf = opened.get(documentId);
  if (!pdf) {
    pdf = Promise.all([library(), link()]).then(([{ getDocument }, url]) => getDocument({
      url, cMapUrl: `${ASSETS}cmaps/`, standardFontDataUrl: `${ASSETS}standard_fonts/`, wasmUrl: `${ASSETS}wasm/`, iccUrl: `${ASSETS}iccs/`,
    }).promise);
    pdf.catch(() => opened.delete(documentId));
  }
  opened.delete(documentId);
  opened.set(documentId, pdf);
  for (const [id, old] of [...opened].slice(0, -KEPT)) {
    opened.delete(id);
    void old.then((loaded) => loaded.loadingTask.destroy(), () => undefined);
  }
  return pdf;
}

/** One page, drawn once it comes near the view, with its quotes marked like a highlighter would. */
function PdfSheet({ pdf, number, width, ratio: given, quotes, onDrawn }: {
  pdf: PDFDocumentProxy;
  number: number;
  width: number;
  ratio: number;
  quotes: Quote[];
  onDrawn?: (number: number, first: HTMLElement | null, missing: Quote[]) => void;
}) {
  const sheet = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const text = useRef<HTMLDivElement>(null);
  const marks = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(!!onDrawn);
  const [ratio, setRatio] = useState(given);
  const [drawn, setDrawn] = useState(0);
  const [boxes, setBoxes] = useState<Box[]>([]);
  const [reading, setReading] = useState(false);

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
    let left = false;
    const placed = quoteBoxes(text.current, quotes);
    const written = placed.filter((each) => each.boxes.length);
    const missing = placed.filter((each) => !each.boxes.length).map(({ quote }) => quote);
    const show = (marked: Placed[], unmarked: Quote[], move: boolean) => {
      if (left) return;
      // The marks are on the page before it scrolls to the first of them.
      flushSync(() => {
        // Claims proved by the same words mark them once.
        setBoxes([...new Map(marked.flatMap((each) => each.boxes).map((box) => [`${box.left} ${box.top}`, box])).values()]);
        setReading(false);
      });
      onDrawn?.(number, move ? marks.current?.querySelector("mark") ?? null : null, unmarked);
    };
    queueMicrotask(() => {
      show(written, [], true);
      if (left || !missing.length) return;
      setReading(true);
      // A page already resting on a mark stays there, and one that can't be read lists its quotes above it.
      pdf.getPage(number).then((page) => drawnBoxes(page, missing, written.length > 0)).then(
        (drawn) => show([...written, ...drawn], drawn.filter((each) => !each.boxes.length).map(({ quote }) => quote), !written.length),
        () => show(written, missing, false),
      );
    });
    return () => { left = true; };
  }, [pdf, number, drawn, quotes, onDrawn]);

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
      {reading && <p role="status" className="sticky top-2 mx-auto w-fit rounded-md border bg-card px-3 py-1.5 text-sm text-card-foreground shadow-sm">Finding the quoted words on this page…</p>}
    </div>
  );
}

/** A quote as the quotes each page marks: its parts where a page break cuts it, each told apart by the words around it. */
function onItsPages(quote: Quote): Quote[] {
  const parts = quote.parts ?? [];
  if (parts.length < 2) return [quote];
  return parts.map((part, at) => ({
    ...quote,
    text: part.text,
    page: part.page,
    before: at ? "" : quote.before,
    after: at === parts.length - 1 ? quote.after : "",
    parts: undefined,
  }));
}

/** A PDF opened at a page with the quotes of its cited pages marked, shown once they are in place. */
export function PdfView({ documentId, link, title, page, pageEnd = page, quotes = NO_QUOTES, waiting = false, className }: {
  documentId: string;
  /** A fresh address of the file, asked for only when the document is not open yet. */
  link: () => Promise<string>;
  title: string;
  page: number;
  /** The last page of the cited passage, which a page break can carry onto the next page. */
  pageEnd?: number;
  /** The quotes to mark, each on the page that prints it, or on the cited page where none is named. */
  quotes?: Quote[];
  /** The quotes are still being found, so the page waits for them before it shows. */
  waiting?: boolean;
  className?: string;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const [pdf, setPdf] = useState<{ doc: PDFDocumentProxy; ratio: number } | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [width, setWidth] = useState(() => 0);
  const [missing, setMissing] = useState<string[]>([]);
  const [placed, setPlaced] = useState(false);

  useEffect(() => {
    let left = false;
    openPdf(documentId, link)
      // Every page takes the cited page's shape until it is drawn, so nothing moves when it is.
      .then(async (doc) => {
        const shape = (await doc.getPage(Math.min(page, doc.numPages))).getViewport({ scale: 1 });
        if (!left) setPdf({ doc, ratio: shape.height / shape.width });
      })
      .catch((error: unknown) => { if (!left) setFailed(error instanceof Error ? error.message : "The document couldn't be opened."); });
    return () => { left = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a new link is asked for only by a new document or attempt.
  }, [documentId, attempt]);

  useEffect(() => {
    const view = scroller.current;
    if (!view) return;
    let timer = 0;
    const measure = () => setWidth(Math.floor(view.clientWidth) - 16);
    measure();
    // The width settles before the pages are drawn again, as a panel may still be opening.
    const observer = new ResizeObserver(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(measure, 120);
    });
    observer.observe(view);
    return () => { observer.disconnect(); window.clearTimeout(timer); };
  }, []);

  const ready = !!pdf && width > 0;
  useEffect(() => {
    if (!ready) return;
    scroller.current?.querySelector(`[data-page="${page}"]`)?.scrollIntoView({ block: "start" });
    const timer = window.setTimeout(() => setPlaced(true), PLACING_MS);
    return () => window.clearTimeout(timer);
  }, [ready, page]);

  // A quote a page break cuts is marked as the words each of its pages prints.
  const marked = useMemo(() => quotes.flatMap(onItsPages), [quotes]);
  // The cited pages run on to the last page a quote names, as a page break can carry one onto it.
  const last = Math.max(pageEnd, page, ...marked.map((quote) => quote.page ?? page));
  const cited = useMemo(() => Array.from({ length: last - page + 1 }, (_, n) => page + n), [page, last]);
  const onPage = useMemo(() => new Map(cited.map((number) => [number, marked.filter((quote) => (quote.page ?? page) === number)])), [cited, marked, page]);
  // Each cited page reports what it marked, and the view settles once every one has.
  const reports = useRef(new Map<number, { first: HTMLElement | null; unmarked: Quote[] }>());
  useEffect(() => { reports.current = new Map(); }, [onPage]);
  const report = useCallback((number: number, first: HTMLElement | null, unmarked: Quote[]) => {
    if (waiting) return;
    reports.current.set(number, { first, unmarked });
    if (cited.some((each) => !reports.current.has(each))) return;
    cited.map((each) => reports.current.get(each)?.first).find(Boolean)?.scrollIntoView({ block: "center" });
    setMissing([...new Set(cited.flatMap((each) => reports.current.get(each)?.unmarked ?? []).map(({ text }) => text))]);
    setPlaced(true);
  }, [waiting, cited]);

  return (
    <div className={cn("flex min-h-0 flex-1 flex-col gap-2", className)}>
      {missing.length > 0 && (
        <div className="max-h-32 shrink-0 overflow-y-auto rounded-md border bg-card px-3 py-2 text-sm">
          <p className="text-xs text-muted-foreground">{cited.length > 1 ? "On these pages it says" : "On this page it says"}</p>
          {missing.map((quote) => <p key={quote} className="mt-1"><mark className="rounded-xs bg-mark box-decoration-clone px-0.5 text-mark-foreground">{quote}</mark></p>)}
        </div>
      )}
      <div ref={scroller} role="document" aria-label={title} aria-busy={!placed} tabIndex={0}
        className="relative min-h-0 flex-1 overflow-y-auto rounded-md border bg-muted p-2 outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
        {failed ? (
          <div role="alert" className="grid justify-items-start gap-2 p-4 text-sm">
            <p>{failed}</p>
            <Button size="sm" variant="outline" onClick={() => { setFailed(null); setAttempt((count) => count + 1); }}>Try again</Button>
          </div>
        ) : ready && pdf && (
          <div className={cn("grid gap-2 transition-opacity duration-150 motion-reduce:transition-none", !placed && "opacity-0")}>
            {Array.from({ length: pdf.doc.numPages }, (_, index) => index + 1).map((number) => (
              <PdfSheet key={number} pdf={pdf.doc} number={number} width={width} ratio={pdf.ratio}
                quotes={onPage.get(number) ?? NO_QUOTES} onDrawn={cited.includes(number) ? report : undefined} />
            ))}
          </div>
        )}
        {!failed && !placed && <div aria-hidden className="absolute inset-2 animate-pulse rounded-sm bg-card/60 motion-reduce:animate-none" />}
      </div>
    </div>
  );
}
