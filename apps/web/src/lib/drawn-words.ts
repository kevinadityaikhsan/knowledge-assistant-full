import type { PDFPageProxy } from "pdfjs-dist";
import type { Worker } from "tesseract.js";

import { type Box, inColumns, type Placed, type Word, wordBoxes } from "@/lib/pdf-quotes";
import type { Quote } from "@/lib/types";

// The build copies the reader's program and its languages here.
const ASSETS = "/ocr-assets";
// English and Indonesian, the languages of the app.
const LANGUAGES = ["eng", "ind"];
// Tesseract's page layouts, its automatic one and sparse text, which reads inside a form's boxes and a table's cells.
const AUTO = "3";
const SPARSE = "11";
// The picture's longer side in pixels is about 150 and 200 dots an inch on A4, as each size reads words the other misses.
const READINGS = [{ layout: AUTO, side: 1732 }, { layout: SPARSE, side: 2338 }];
// The share of the words around a quote that shows it was read where it stands.
const SURE = 0.5;
// Quarter turns clockwise, as a page can be printed sideways.
const TURNS = [0, 1, 3];

// Each page's lines under each reading, read once while its document stays open.
const read = new WeakMap<PDFPageProxy, Map<string, Promise<Word[][]>>>();

async function start(): Promise<Worker> {
  const { createWorker } = await import("tesseract.js");
  // Its own promise never settles when a language fails to load, which it reports to this handler alone.
  return new Promise((resolve, reject) => {
    createWorker(LANGUAGES, undefined, {
      workerPath: `${ASSETS}/worker.min.js`, corePath: ASSETS, langPath: ASSETS, workerBlobURL: false, errorHandler: reject,
    }).then(resolve, reject);
  });
}

function turnedBack(box: Box, turns: number): Box {
  if (!turns) return box;
  return turnedBack({ left: box.top, top: 100 - box.left - box.width, width: box.height, height: box.width }, turns - 1);
}

async function readLines(page: PDFPageProxy, { layout, side }: typeof READINGS[number], turn: number, reader: Worker): Promise<Word[][]> {
  const { width, height } = page.getViewport({ scale: 1 });
  const viewport = page.getViewport({ scale: side / Math.max(width, height), rotation: (page.rotate + turn * 90) % 360 });
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(viewport.width);
  canvas.height = Math.round(viewport.height);
  await page.render({ canvas, viewport }).promise;
  const { data } = await reader.recognize(canvas, { tessedit_pageseg_mode: layout } as object, { blocks: true, text: false });
  const lines = (data.blocks ?? []).flatMap((block) => block.paragraphs.flatMap((paragraph) => paragraph.lines))
    .map((line) => line.words.map(({ text, bbox }) => ({ text, box: {
      left: (bbox.x0 / canvas.width) * 100, top: (bbox.y0 / canvas.height) * 100,
      width: ((bbox.x1 - bbox.x0) / canvas.width) * 100, height: ((bbox.y1 - bbox.y0) / canvas.height) * 100,
    } })));
  return (layout === SPARSE ? inColumns(lines) : lines).map((words) => words.map(({ text, box }) => ({ text, box: turnedBack(box, turn) })));
}

function sure({ boxes, agreed }: Placed): boolean {
  return boxes.length > 0 && agreed >= SURE;
}

/** The surer of two readings of a quote, as one can miss its words where they stand and hold them elsewhere. */
export function surer(first: Placed, next: Placed): Placed {
  return next.boxes.length && (!first.boxes.length || (!sure(first) && next.agreed > first.agreed)) ? next : first;
}

/** Where quotes sit on a page as it is drawn, for words its text layer lacks, as on a scan or in a filled form. */
export async function drawnBoxes(page: PDFPageProxy, quotes: Quote[], upright: boolean): Promise<Placed[]> {
  const known = read.get(page) ?? new Map<string, Promise<Word[][]>>();
  read.set(page, known);
  let placed: Placed[] = quotes.map((quote) => ({ quote, boxes: [], agreed: 0 }));
  let reader: Promise<Worker> | null = null;
  try {
    for (const turn of upright ? [0] : TURNS) {
      for (const reading of READINGS) {
        const key = `${turn} ${reading.layout}`;
        let lines = known.get(key);
        if (!lines) {
          const started = reader ??= start();
          lines = started.then((worker) => readLines(page, reading, turn, worker));
          known.set(key, lines);
          lines.catch(() => known.delete(key));
        }
        const found = wordBoxes(await lines, quotes);
        placed = placed.map((best, index) => surer(best, found[index]));
        if (placed.every(sure)) return placed;
      }
      // A page that holds one of its quotes is the right way up.
      if (placed.some(({ boxes }) => boxes.length)) break;
    }
  } finally {
    // The reader holds its languages in memory, so it leaves with the page it was started for.
    void reader?.then((worker) => worker.terminate(), () => undefined);
  }
  return placed;
}
